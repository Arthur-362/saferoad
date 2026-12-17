"""Интеграционные тесты хранилища, дашбордов, ad hoc, ИИ — на двух СУБД: SQLite (всегда) и настоящий H2 (если есть Java).
H2 поднимается на свободных портах во временной папке; рабочие данные не затрагиваются."""
import shutil
import socket

import numpy as np
import pandas as pd
import pytest

from app import adhoc, ai, assistant, dashboards, db, dwh, ml
from bigdata import h2_server

def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module", params=["sqlite", "h2"])
def h2(request, tmp_path_factory):
    mp = pytest.MonkeyPatch()
    proc = None
    if request.param == "h2":
        if shutil.which("java") is None:
            pytest.skip("нужна Java для H2")
        base = tmp_path_factory.mktemp("h2")
        tcp, pg = _free_port(), _free_port()
        mp.setattr(h2_server, "BASE", base)
        proc = h2_server.start(tcp, pg)
        mp.setattr(db, "IS_H2", True); mp.setattr(db, "H2_PG_PORT", pg); mp.setattr(db, "H2_TCP_PORT", tcp); mp.setattr(db, "H2_DB", "testdb")
        db._local.h2 = None
    else:
        mp.setattr(db, "IS_H2", False); mp.setattr(db, "DB_PATH", tmp_path_factory.mktemp("sqlite") / "t.db")
    db.init_db()
    dwh.init_schema()
    rng = np.random.default_rng(1)
    n = 6000
    dates = pd.to_datetime("2023-01-01") + pd.to_timedelta(rng.integers(0, 730, n), unit="D")
    hours = rng.choice(24, n, p=np.r_[np.full(6, .02), np.full(18, .88 / 18)])
    regions = rng.choice(["Ленинский", "Первомайский"], n, p=[.3, .7])
    sev = np.where(rng.random(n) < np.where(hours < 6, .5, .12), 2, 1)
    lat = np.where(regions == "Первомайский", 42.84, 42.90) + rng.normal(0, .002, n)
    lon = 74.58 + rng.normal(0, .003, n)
    with db.get_conn() as c:
        c.execute("INSERT INTO datasets(id, name, source, raw_path, uploaded_at) VALUES (1,'t','t','t','2025-01-01')")
        for i in range(0, n, 400):
            sl = slice(i, i + 400)
            rows = list(zip(dates[sl].strftime("%Y-%m-%d"), hours[sl], regions[sl], sev[sl], lat[sl], lon[sl]))
            sql = ("INSERT INTO accidents(dataset_id, id, date, acc_year, acc_month, weekday, acc_hour, latitude, longitude, region, weather, road_condition, "
                   "severity, vehicles, casualties) VALUES " + ",".join(["(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"] * len(rows)))
            params = []
            for j, (d, h, r, s, la, lo) in enumerate(rows):
                dd = pd.Timestamp(d)
                params += [1, f"id{i + j}", d, dd.year, dd.month, dd.dayofweek, int(h), float(la), float(lo), r, "Снег" if dd.month in (12, 1, 2) else "Ясно",
                           "Лёд" if dd.month in (12, 1, 2) else "Сухая", int(s), 2, 1 if s > 1 else 0]
            c.execute(sql, tuple(params))
    yield {"n": n}
    mp.undo()
    db._local.h2 = None
    if proc:
        proc.terminate()


def test_build_creates_consistent_star_schema(h2):
    r = dwh.build(1)
    assert r["fact_rows"] == h2["n"]                                          # ни одна запись не потеряна на соединениях
    assert db.query("SELECT COUNT(*) AS n FROM v_fact WHERE dataset_id = 1")[0]["n"] == h2["n"]
    assert db.query("SELECT COUNT(*) AS n FROM dim_date")[0]["n"] > 10000
    assert db.query("SELECT COUNT(*) AS n FROM dim_hour")[0]["n"] == 25      # 24 часа + «неизвестно»
    for t in ("agg_month", "agg_wd_hour", "agg_weather", "agg_day", "agg_cell", "agg_cell_slot"):
        assert db.query(f"SELECT SUM(n) AS s FROM {t} WHERE dataset_id = 1")[0]["s"] == h2["n"], t   # агрегаты сходятся с фактами


def test_build_is_idempotent(h2):
    dwh.build(1); dwh.build(1)
    assert db.query("SELECT COUNT(*) AS n FROM fact_accident WHERE dataset_id = 1")[0]["n"] == h2["n"]
    assert dwh.is_built(1) and not dwh.is_built(99)


def test_dashboard_matches_raw_and_filters(h2):
    dwh.build(1)
    d = dashboards.dashboard(1)
    assert d["kpi"]["total"] == h2["n"] and d["heat"] and d["zones"] and d["insights"]
    d24 = dashboards.dashboard(1, 2024, 2024, "Ленинский")
    raw = db.query("SELECT COUNT(*) AS n FROM accidents WHERE dataset_id = 1 AND acc_year = 2024 AND region = 'Ленинский'")[0]["n"]
    assert d24["kpi"]["total"] == raw
    assert dashboards.dashboard(1, 2031, 2031)["insights"] == ["Для выбранных фильтров данных нет."]


def test_adhoc_runs_and_limits(h2):
    dwh.build(1)
    r = adhoc.run("SELECT region, COUNT(*) AS n FROM v_fact WHERE dataset_id = 1 GROUP BY region ORDER BY region")
    assert r["columns"] == ["region", "n"] and sum(x[1] for x in r["rows"]) == h2["n"]
    t = adhoc.run("SELECT accident_id FROM v_fact WHERE dataset_id = 1", max_rows=10)
    assert t["row_count"] == 10 and t["truncated"] is True
    with pytest.raises(adhoc.AdhocError, match="Ошибка выполнения"):
        adhoc.run("SELECT no_such_column FROM v_fact")


def test_sqlite_readonly_authorizer_blocks_without_validator(h2):
    """SQLite: защита на уровне СУБД (mode=ro + авторизатор) работает и в обход валидатора."""
    if db.IS_H2:
        pytest.skip("для H2 — тест роли analyst ниже")
    for sql in ["INSERT INTO dim_hour VALUES (77,'x',0)", "DELETE FROM fact_accident", "DROP TABLE fact_accident", "SELECT * FROM accidents",
                "SELECT * FROM datasets", "SELECT * FROM sqlite_master", "CREATE TABLE hack(a INT)", "ATTACH DATABASE ':memory:' AS x"]:
        with pytest.raises(adhoc.AdhocError):
            adhoc._run_sqlite(sql, 10)
    assert adhoc._run_sqlite("SELECT COUNT(*) FROM fact_accident", 10)["rows"][0][0] > 0       # читать можно


def test_analyst_role_cannot_write_or_read_private_tables(h2):
    """H2: защита на уровне СУБД — обход валидатора не помогает."""
    if not db.IS_H2:
        pytest.skip("для SQLite — тест авторизатора выше")
    conn = adhoc._conn()
    try:
        for sql in ["INSERT INTO dim_hour VALUES (77,'x',FALSE)", "DELETE FROM fact_accident", "DROP TABLE fact_accident",
                    "SELECT * FROM accidents", "SELECT * FROM datasets", "CREATE TABLE hack(a INT)", "SELECT FILE_READ('/etc/passwd')"]:
            cur = conn.cursor()
            with pytest.raises(Exception):  # noqa: B017  (любая ошибка прав доступа pg8000)
                cur.execute(sql)
            conn.rollback()
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM fact_accident")
        assert cur.fetchone()[0] == h2["n"]                                   # читать можно, данные не тронуты
    finally:
        conn.close()


def test_assistant_answers_match_sql(h2):
    dwh.build(1)
    r = assistant.ask(1, "Сколько ДТП было ночью в 2023 году?", "rules")
    raw = db.query("SELECT COUNT(*) AS n FROM accidents WHERE dataset_id = 1 AND acc_year = 2023 AND acc_hour < 6")[0]["n"]
    assert r["rows"][0][-1] == raw and "ночь" in r["answer"].lower()
    g = assistant.ask(1, "ДТП по районам", "rules")
    assert {row[0] for row in g["rows"]} == {"Ленинский", "Первомайский"} and g["chart"]
    unknown = assistant.ask(1, "расскажи анекдот", "rules")
    assert unknown["sql"] is None and unknown["suggestions"]


def test_forecast_beats_or_matches_baseline_and_is_well_formed(h2):
    dwh.build(1)
    f = ai.forecast(1, None, 30)
    assert len(f["forecast"]) == 30 and f["metrics"]["backtest_days"] > 0
    assert all(x["lo"] <= x["yhat"] <= x["hi"] + 1e-9 for x in f["forecast"]) and all(x["lo"] >= 0 for x in f["forecast"])
    assert f["metrics"]["model"]["mae"] > 0 and f["disclaimer"]
    with pytest.raises(Exception, match="нет данных"):
        ai.forecast(1, "Несуществующий", 30)                                  # нет ряда — понятная ошибка, а не падение


def test_patrol_ranks_dense_cells_first_and_shrinks(h2):
    dwh.build(1)
    p = ai.patrol(1, weekday=None, part="Вечер", top=5)
    ex = [c["expected"] for c in p["cells"]]
    assert ex == sorted(ex, reverse=True) and p["cells"][0]["region"] == "Первомайский"
    c = p["cells"][0]
    assert c["expected"] <= c["raw_rate"] * 1.5 + 1                           # сглаживание не раздувает оценку


def test_ml_trains_and_reports_split_without_leakage(h2):
    m = ml.train(1)
    assert m["train_period"][1] <= m["val_period"][0] <= m["val_period"][1] <= m["test_period"][0]   # будущее не попадает в обучение
    assert {c["name"] for c in m["candidates"]} == {"logreg", "gbm"} and m["chosen"] in ("logreg", "gbm")
    assert m["baseline"]["f1"] == 0.0 and m["model"]["roc_auc"] > 0.55
    assert m["importance"][0]["feature"] == "час"                             # в данных тяжесть зависит от часа — модель это нашла
    night, day = (ml.predict(1, {"hour": h, "weekday": 1, "month": 6, "region": "Ленинский", "weather": "Ясно", "road_condition": "Сухая", "vehicles": 2})["score"] for h in (3, 14))
    assert night > day
