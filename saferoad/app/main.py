"""FastAPI-приложение SafeRoad AI: REST API + статический веб-интерфейс."""
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

import json
import os
import threading

from . import adhoc, ai, analytics, assistant, auth, cassandra_store, dashboards, db, dwh, ml, pipeline, spark_runner
from .config import LOG_PATH, PROCESSING_VERSION, SAMPLE_CSV
from .db import DbUnavailable, init_db
from .logger import logger
from .pipeline import DataError

STATIC = Path(__file__).parent / "static"            # публичный сайт (виден всем)
ADMIN_UI = Path(__file__).parent / "admin_ui"         # консоль администратора (отдаётся только после входа)


def seed_sample_if_empty() -> None:
    """При первом запуске загружаем демонстрационный набор, чтобы система сразу работала."""
    if db.IS_H2 or pipeline.list_datasets() or not SAMPLE_CSV.exists():
        return   # в режиме H2 данные грузит Spark-конвейер (run_bigdata.py)
    try:
        res = pipeline.import_file(SAMPLE_CSV.name, SAMPLE_CSV.read_bytes(),
                                   "Синтетический демонстрационный набор (scripts/generate_sample_data.py)")
        dwh.build(res["dataset_id"])          # хранилище сразу готово: дашборды, ad hoc и ИИ работают с первой секунды
    except Exception as e:  # noqa: BLE001
        logger.error("Не удалось загрузить демо-набор: %s", e)


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        auth.announce()
        init_db()
        dwh.init_schema()          # таблицы хранилища (и в H2 — роль analyst только для чтения)
        seed_sample_if_empty()
        threading.Thread(target=_warmup, daemon=True).start()
    except DbUnavailable as e:      # приложение стартует, а API объясняет, что делать
        logger.error("%s", e)
    yield


app = FastAPI(title="SafeRoad AI", version="0.8", lifespan=lifespan)


@app.middleware("http")
async def timing(request: Request, call_next):
    t = time.perf_counter()
    resp = await call_next(request)
    ms = (time.perf_counter() - t) * 1000
    resp.headers["X-Process-Time-ms"] = f"{ms:.0f}"
    if request.url.path.startswith("/api/"):
        logger.info("%s %s -> %s за %.0f мс", request.method, request.url.path, resp.status_code, ms)
    return resp


@app.exception_handler(DataError)
async def data_error_handler(_, exc: DataError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(DbUnavailable)
async def db_unavailable_handler(_, exc: DbUnavailable):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(cassandra_store.CassandraUnavailable)
async def cassandra_error_handler(_, exc):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(ValueError)
async def value_error_handler(_, exc: ValueError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


_CACHE: dict = {}


def cached(name: str, dataset_id: int, key_extra, fn):
    """Кэш результатов тяжёлых запросов. Ключ включает время обработки набора, поэтому после
    загрузки/повторной обработки (в т.ч. из командной строки) старые ответы не отдаются."""
    ver = db.query("SELECT processed_at FROM datasets WHERE id=?", (dataset_id,))
    key = (name, dataset_id, ver[0]["processed_at"] if ver else None, repr(key_extra))
    if key not in _CACHE:
        if len(_CACHE) >= 128:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = fn()
    return _CACHE[key]


def _warmup() -> None:
    """Прогрев кэша тяжёлых запросов без фильтров (главная, аналитика, карта, зоны, дашборд) в фоне после старта."""
    try:
        ds = pipeline.list_datasets()[0]["id"]
        f = analytics.Filters.build(ds)
        cached("options", ds, None, lambda: analytics.filter_options(ds))
        cached("summary", ds, f, lambda: analytics.summary(f))
        cached("hotspots", ds, (f, 500, 15, None), lambda: analytics.hotspots(f, 500, 15, None))
        cached("map", ds, f, lambda: analytics.map_points(f))
        if dwh.is_built(ds):
            cached("dash", ds, (None, None, None), lambda: dashboards.dashboard(ds, None, None, None))
        logger.info("Кэш прогрет для набора %s", ds)
        if os.environ.get("AUTO_TRAIN", "1") == "1" and ml.needs_retrain(ds):
            ml.train(ds)           # чтобы «Оценка условий» на публичном сайте работала сразу
            logger.info("Модель оценки тяжести обучена автоматически для набора %s", ds)
    except Exception as e:  # noqa: BLE001
        logger.warning("Прогрев кэша не выполнен: %s", e)


def _latest_id() -> int:
    ds = pipeline.list_datasets()
    if not ds:
        raise HTTPException(404, "Данные пока не загружены. Администратор может загрузить их в панели управления.")
    return ds[0]["id"]


def get_filters(
    dataset_id: int | None = None, date_from: str | None = None, date_to: str | None = None,
    region: str | None = Query(None, description="значения через |"),
    weekday: str | None = Query(None, description="0..6 через запятую"),
    hour_from: int | None = Query(None, ge=0, le=23), hour_to: int | None = Query(None, ge=0, le=23),
    weather: str | None = Query(None, description="значения через |"),
    severity: str | None = Query(None, description="1,2,3 через запятую"),
) -> analytics.Filters:
    ds = dataset_id or _latest_id()
    return analytics.Filters.build(ds, date_from, date_to, region, weekday, hour_from, hour_to, weather, severity)


# =====================================================================================
#  ПУБЛИЧНЫЙ API — доступен всем посетителям сайта (только чтение, без служебных данных)
# =====================================================================================
public = APIRouter(prefix="/api", tags=["Публичный сайт"])


@public.get("/dataset")
def current_dataset():
    """Краткие сведения об активном наборе данных (без путей к файлам и технических деталей)."""
    ds = pipeline.list_datasets()
    if not ds:
        return {"available": False}
    d = ds[0]
    return {"available": True, "name": d["name"], "source": d["source"], "rows": d["rows_out"],
            "updated_at": d["processed_at"], "dwh_ready": dwh.is_built(d["id"])}


@public.get("/options")
def options(dataset_id: int | None = None):
    ds = dataset_id or _latest_id()
    return cached("options", ds, None, lambda: analytics.filter_options(ds))


@public.get("/summary")
def summary(f: analytics.Filters = Depends(get_filters)):
    return cached("summary", f.dataset_id, f, lambda: analytics.summary(f))


@public.get("/map")
def map_data(f: analytics.Filters = Depends(get_filters)):
    return cached("map", f.dataset_id, f, lambda: analytics.map_points(f))


@public.get("/hotspots")
def hotspots(f: analytics.Filters = Depends(get_filters), cell_m: int = Query(500, ge=100, le=3000),
             top: int = Query(15, ge=1, le=100), level: str | None = None):
    return cached("hotspots", f.dataset_id, (f, cell_m, top, level), lambda: analytics.hotspots(f, cell_m, top, level))


@public.get("/export/summary.csv")
def export(f: analytics.Filters = Depends(get_filters)):
    data = "\ufeff" + analytics.export_csv(f)     # BOM — чтобы Excel открыл кириллицу
    return Response(data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="saferoad_summary.csv"'})


@public.get("/dashboard")
def dashboard(dataset_id: int | None = None, year_from: int | None = None, year_to: int | None = None,
              region: str | None = None):
    ds = _ds(dataset_id)
    if not dwh.is_built(ds):
        raise HTTPException(409, "Расширенные дашборды пока недоступны: данные ещё готовятся.")
    return cached("dash", ds, (year_from, year_to, region), lambda: dashboards.dashboard(ds, year_from, year_to, region or None))


@public.get("/ml/overview")
def ml_overview(dataset_id: int | None = None):
    """Краткая сводка о качестве модели для посетителей (подробности и обучение — только в панели администратора)."""
    m = ml.get_metrics(_ds(dataset_id))
    if not m:
        return {"trained": False}
    return {"trained": True, "model": m.get("chosen_label"), "task": m.get("task"), "n_test": m.get("n_test"),
            "test_period": m.get("test_period"), "roc_auc": m["model"].get("roc_auc"), "f1": m["model"].get("f1"),
            "baseline_f1": m["baseline"].get("f1"), "recall": m["model"].get("recall"), "precision": m["model"].get("precision"),
            "disclaimer": m.get("disclaimer")}


@public.post("/ml/predict")
def ml_predict(params: dict, dataset_id: int | None = None):
    return ml.predict(_ds(dataset_id), params)


@public.get("/ai/forecast")
def ai_forecast(dataset_id: int | None = None, region: str | None = None, horizon: int = Query(30, ge=7, le=120)):
    ds = _ds(dataset_id)
    return cached("forecast", ds, (region, horizon), lambda: ai.forecast(ds, region or None, horizon))


@public.get("/ai/patrol")
def ai_patrol(dataset_id: int | None = None, weekday: int | None = Query(None, ge=0, le=6), part: str | None = None,
              region: str | None = None, metric: str = Query("all", pattern="^(all|severe)$"), top: int = Query(10, ge=1, le=50)):
    ds = _ds(dataset_id)
    if part not in (None, "", "Ночь", "Утро", "День", "Вечер"):
        raise HTTPException(400, "Часть суток: Ночь, Утро, День или Вечер.")
    return cached("patrol", ds, (weekday, part, region, metric, top),
                  lambda: ai.patrol(ds, weekday, part or None, region or None, metric, top))


PUBLIC_LLM = os.environ.get("PUBLIC_LLM", "0") == "1"      # разрешить посетителям режим llm (расходует ключ API)


@public.post("/ai/ask")
def ai_ask(request: Request, body: dict, dataset_id: int | None = None):
    ds = _ds(dataset_id)
    admin = auth.is_admin(request)
    engine = str(body.get("engine", "auto"))
    if not admin and not PUBLIC_LLM:
        engine = "rules"           # посетители не тратят ключ языковой модели
    res = assistant.ask(ds, str(body.get("question", "")), engine)
    if not admin:              # посетителю достаточно ответа, таблицы и графика; SQL и служебные поля — только администратору
        res = {k: v for k, v in res.items() if k not in ("sql", "llm_available")}
    return res


@public.get("/ai/status")
def ai_status(request: Request):
    admin = auth.is_admin(request)
    return {"examples": assistant.HELP, "can_choose_engine": admin or PUBLIC_LLM,
            "llm_available": assistant.llm_available() if (admin or PUBLIC_LLM) else False}


@public.get("/about")
def about():
    ds = pipeline.list_datasets()
    return {
        "name": "SafeRoad AI", "processing_version": PROCESSING_VERSION,
        "dataset": {"name": ds[0]["name"], "source": ds[0]["source"], "updated_at": ds[0]["processed_at"],
                    "rows": ds[0]["rows_out"]} if ds else None,
        "rules": pipeline.RULES,
        "limitations": [
            "Историческая статистика может быть неполной и неоднородной.",
            "Модель нельзя переносить на другой регион без перепроверки.",
            "Корреляция признака с авариями не доказывает причинно-следственную связь.",
            "Без данных о трафике рейтинг зон показывает концентрацию ДТП, а не риск на поездку.",
            "Оценка модели — не вероятность конкретной аварии и не официальное предупреждение.",
            "Прогноз по дням — статистический, по прошлым данным; не учитывает погоду, ремонты, события и изменения правил.",
            "Рейтинг «зон внимания» отражает концентрацию ДТП в прошлом, а не причины аварий и не риск на поездку.",
        ],
    }


def _ds(dataset_id: int | None) -> int:
    return dataset_id or _latest_id()


# ---------- вход / выход ----------

@public.post("/auth/login")
def login(request: Request, body: dict):
    if not auth.check_login(request, str(body.get("username", "")), str(body.get("password", ""))):
        raise HTTPException(401, "Неверный логин или пароль.")
    resp = JSONResponse({"ok": True})
    resp.set_cookie(auth.COOKIE, auth.make_token(auth.ADMIN_USER), max_age=auth.SESSION_TTL, httponly=True,
                    samesite="strict", secure=request.url.scheme == "https", path="/")
    return resp


@public.post("/auth/logout")
def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE, path="/")
    return resp


@public.get("/auth/me")
def me(request: Request):
    return {"admin": auth.is_admin(request)}


# =====================================================================================
#  API АДМИНИСТРАТОРА — каждый эндпоинт требует входа (401 без cookie сессии)
# =====================================================================================
admin = APIRouter(prefix="/api/admin", tags=["Администратор"], dependencies=[Depends(auth.require_admin)])


@admin.get("/overview")
def admin_overview():
    """Сводка состояния системы для стартового экрана панели."""
    ds = pipeline.list_datasets()
    cur = ds[0] if ds else None
    try:
        cass = cassandra_store.status()
    except Exception as e:  # noqa: BLE001
        cass = {"available": False, "message": str(e)}
    metrics = ml.get_metrics(cur["id"]) if cur else None
    return {
        "backend": "H2 + Apache Spark (режим Big Data)" if db.IS_H2 else "SQLite + pandas (локальный режим)",
        "version": app.version, "processing_version": PROCESSING_VERSION,
        "datasets": len(ds), "dataset": cur,
        "dwh": dwh.status(cur["id"]) if cur else None,
        "cassandra": cass,
        "model": {"trained": bool(metrics), "name": (metrics or {}).get("chosen_label"),
                  "roc_auc": ((metrics or {}).get("model") or {}).get("roc_auc")},
        "llm_available": assistant.llm_available(), "public_llm": PUBLIC_LLM,
    }


@admin.get("/logs")
def admin_logs(lines: int = Query(200, ge=10, le=1000)):
    """Последние строки журнала действий (пароли и содержимое записей в журнал не попадают)."""
    if not LOG_PATH.exists():
        return {"lines": []}
    with open(LOG_PATH, encoding="utf-8", errors="replace") as f:
        tail = f.readlines()[-lines:]
    return {"lines": [x.rstrip("\n") for x in tail]}


# --- данные ---

@admin.get("/datasets")
def datasets():
    return pipeline.list_datasets()


@admin.get("/datasets/{dataset_id}/report")
def dataset_report(dataset_id: int):
    r = pipeline.get_report(dataset_id)
    if r is None:
        raise HTTPException(404, "Набор не найден.")
    return r


@admin.post("/upload")
async def upload(file: UploadFile = File(...), source: str = Form("")):
    content = await file.read()
    if db.IS_H2:   # большие данные: очистка и загрузка выполняются Apache Spark
        return await run_in_threadpool(spark_runner.import_file, file.filename or "", content, source)
    res = await run_in_threadpool(pipeline.import_file, file.filename or "", content, source)
    try:
        res["dwh"] = await run_in_threadpool(dwh.build, res["dataset_id"])
        _CACHE.clear()
    except Exception as e:  # noqa: BLE001      # ошибка хранилища не должна терять успешно загруженные данные
        res["dwh_error"] = f"{type(e).__name__}: {str(e)[:300]}"
    return res


@admin.post("/datasets/{dataset_id}/reprocess")
def reprocess(dataset_id: int):
    if db.IS_H2:
        rows = db.query("SELECT raw_path FROM datasets WHERE id=?", (dataset_id,))
        if not rows:
            raise HTTPException(404, "Набор не найден.")
        return spark_runner.reprocess(dataset_id, rows[0]["raw_path"])
    res = pipeline.reprocess(dataset_id)
    dwh.build(dataset_id)
    _CACHE.clear()
    return res


# --- хранилище данных ---

@admin.post("/dwh/build")
def dwh_build(dataset_id: int | None = None):
    r = dwh.build(_ds(dataset_id))
    _CACHE.clear()
    return r


@admin.get("/dwh/status")
def dwh_status(dataset_id: int | None = None):
    return dwh.status(dataset_id)


# --- ad hoc SQL ---

@admin.get("/adhoc/schema")
def adhoc_schema():
    return adhoc.schema()


@admin.get("/adhoc/examples")
def adhoc_examples(dataset_id: int | None = None):
    ds = _ds(dataset_id)
    return [{"title": t, "sql": q.replace("{ds}", str(ds))} for t, q in adhoc.EXAMPLES]


@admin.post("/adhoc")
def adhoc_run(body: dict):
    return adhoc.run(str(body.get("sql", "")))


# --- модель ИИ ---

@admin.post("/ml/train")
def ml_train(dataset_id: int | None = None):
    r = ml.train(_ds(dataset_id))
    _CACHE.clear()
    return r


@admin.get("/ml/metrics")
def ml_metrics(dataset_id: int | None = None):
    return ml.get_metrics(_ds(dataset_id)) or {}


@admin.get("/ml/spark")
def ml_spark(dataset_id: int | None = None):
    """Результаты последнего запуска Spark MLlib (python -m bigdata.spark_ml)."""
    rows = db.query("SELECT metrics_json FROM ml_runs WHERE dataset_id=? AND engine=?", (_ds(dataset_id), "spark-mllib"))
    return json.loads(rows[0]["metrics_json"]) if rows else {}


# --- Cassandra ---

@admin.get("/cassandra/status")
def cassandra_status():
    return cassandra_store.status()


@admin.post("/cassandra/load")
def cassandra_load(dataset_id: int | None = None):
    return cassandra_store.load(_ds(dataset_id))


@admin.get("/cassandra/feed")
def cassandra_feed(region: str, ym: str, dataset_id: int | None = None, limit: int = Query(20, ge=1, le=200)):
    return cassandra_store.feed(_ds(dataset_id), region, ym, limit)


@admin.get("/cassandra/daily")
def cassandra_daily(region: str, dataset_id: int | None = None, limit: int = Query(30, ge=1, le=1000)):
    return cassandra_store.daily(_ds(dataset_id), region, limit)


app.include_router(public)
app.include_router(admin)


# =====================================================================================
#  СТРАНИЦЫ
# =====================================================================================
NO_STORE = {"Cache-Control": "no-store"}
ADMIN_ASSETS = {"console.js": "text/javascript", "console.css": "text/css"}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/admin")
def admin_page(request: Request):
    """Один адрес, две страницы: без входа — форма входа, после входа — консоль администратора.
    Разметка консоли лежит в app/admin_ui и посетителям не отдаётся."""
    page = ADMIN_UI / "console.html" if auth.is_admin(request) else STATIC / "login.html"
    return FileResponse(page, headers=NO_STORE)


@app.get("/admin-assets/{name}")
def admin_asset(name: str, _: str = Depends(auth.require_admin)):
    if name not in ADMIN_ASSETS:
        raise HTTPException(404, "Не найдено.")
    return FileResponse(ADMIN_UI / name, media_type=ADMIN_ASSETS[name], headers=NO_STORE)


app.mount("/static", StaticFiles(directory=STATIC), name="static")
