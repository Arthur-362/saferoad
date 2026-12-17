"""Конвейер: загрузка -> валидация -> очистка -> сохранение.

Правила очистки (версия PROCESSING_VERSION) описаны в RULES и показываются пользователю.
Повторная обработка одного и того же сырого файла даёт одинаковый результат.
"""
import io
import json
import re
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from .config import (ALLOWED_EXT, MAX_UPLOAD_MB, PROCESSING_VERSION, RAW_DIR)
from .db import get_conn
from .logger import logger


class DataError(Exception):
    """Понятная пользователю ошибка данных."""


# Синонимы колонок (в нижнем регистре, пробелы -> «_»). Часть — из STATS19 и Kaggle-датасетов.
ALIASES = {
    "id": ["id", "accident_index", "accident_id", "crash_id", "номер", "id_дтп"],
    "date": ["date", "accident_date", "crash_date", "datetime", "timestamp", "дата"],
    "time": ["time", "crash_time", "время"],
    "latitude": ["latitude", "lat", "широта"],
    "longitude": ["longitude", "lon", "lng", "long", "долгота"],
    "region": ["region", "district", "local_authority_(district)", "borough", "city",
               "state", "район", "регион"],
    "weather": ["weather", "weather_conditions", "weather_condition", "погода"],
    "road_condition": ["road_condition", "road_surface_conditions", "road_surface",
                       "состояние_дороги", "покрытие"],
    "severity": ["severity", "accident_severity", "crash_severity", "тяжесть"],
    "vehicles": ["vehicles", "number_of_vehicles", "vehicle_count", "кол-во_тс"],
    "casualties": ["casualties", "number_of_casualties", "injured", "пострадавшие"],
}
REQUIRED = ["date"]  # остальные поля опциональны — недостающее не выдумываем

RULES = [
    "Названия колонок приводятся к стандартным (поддерживаются синонимы, в т.ч. STATS19).",
    "Даты приводятся к формату ГГГГ-ММ-ДД; строки с нераспознанной датой или датой вне 1990–сегодня исключаются.",
    "Час берётся из колонки времени или из даты; если времени нет — час остаётся пустым (не подставляется).",
    "Дубликаты удаляются: по идентификатору (если он есть) и по полному совпадению строк.",
    "Координаты вне допустимых диапазонов (или 0,0) заменяются пустыми значениями; запись сохраняется с отметкой «без координат».",
    "Тяжесть приводится к шкале 1 — лёгкая, 2 — тяжёлая, 3 — со смертельным исходом; непонятные значения остаются пустыми.",
    "Отрицательные и нечисловые значения числа ТС / пострадавших заменяются пустыми.",
    "Пропуски не заполняются выдуманными значениями: неизвестное остаётся пустым.",
    "Исходный файл сохраняется отдельно в data/raw без изменений.",
]

SEV_TEXT = {
    "slight": 1, "light": 1, "minor": 1, "лёгкая": 1, "легкая": 1, "лёгкий": 1,
    "serious": 2, "severe": 2, "heavy": 2, "тяжёлая": 2, "тяжелая": 2, "серьёзная": 2,
    "fatal": 3, "death": 3, "смертельная": 3, "со смертельным исходом": 3,
}


# ---------- чтение файла ----------

def validate_upload(filename: str, content: bytes) -> None:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_EXT:
        raise DataError(f"Неподдерживаемый формат «{ext or 'без расширения'}». Загрузите файл .csv.")
    if not content or not content.strip():
        raise DataError("Файл пустой.")
    if len(content) > MAX_UPLOAD_MB * 1024 * 1024:
        raise DataError(f"Файл больше {MAX_UPLOAD_MB} МБ. Используйте выборку.")


def read_csv_bytes(content: bytes) -> pd.DataFrame:
    text = None
    for enc in ("utf-8-sig", "cp1251", "latin-1"):
        try:
            text = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise DataError("Не удалось определить кодировку файла.")
    first = text.splitlines()[0] if text.splitlines() else ""
    sep = max([",", ";", "\t"], key=first.count)
    try:
        df = pd.read_csv(io.StringIO(text), sep=sep, dtype=str, keep_default_na=False)
    except Exception as e:  # noqa: BLE001
        raise DataError(f"Не удалось прочитать CSV: {e}") from e
    if df.empty:
        raise DataError("В файле нет строк с данными.")
    return df


def _norm(c: str) -> str:
    return re.sub(r"\s+", "_", str(c).strip().lower())


def map_columns(df: pd.DataFrame):
    """Возвращает (df со стандартными колонками, mapping, исходное имя колонки тяжести)."""
    norm_to_orig = {_norm(c): c for c in df.columns}
    mapping = {}
    for std, names in ALIASES.items():
        for n in names:
            if n in norm_to_orig:
                mapping[std] = norm_to_orig[n]
                break
    missing = [c for c in REQUIRED if c not in mapping]
    if missing:
        raise DataError(
            "Отсутствуют обязательные колонки: " + ", ".join(missing) +
            ". Найденные колонки: " + ", ".join(map(str, df.columns[:15])))
    out = pd.DataFrame({std: df[orig] for std, orig in mapping.items()})
    return out, mapping


# ---------- очистка ----------

def _parse_dates(s: pd.Series) -> pd.Series:
    """Пробует ISO, затем день-первым; выбирает вариант с меньшим числом ошибок."""
    a = pd.to_datetime(s, errors="coerce", dayfirst=False, format="mixed")
    b = pd.to_datetime(s, errors="coerce", dayfirst=True, format="mixed")
    na, nb = a.isna().sum(), b.isna().sum()
    if na != nb:
        return a if na < nb else b
    # ничья (даты неоднозначны, напр. 05/01/2024): для формата ДД/ММ/ГГГГ берём «день первым»
    local = s.astype(str).str.match(r"^\s*\d{1,2}[./-]\d{1,2}[./-]\d{4}").mean() > 0.5
    return b if local else a


def _parse_hour(time_s: pd.Series) -> pd.Series:
    t = pd.to_datetime(time_s, errors="coerce", format="mixed")
    return t.dt.hour


def _norm_severity(s: pd.Series, orig_name: str | None) -> pd.Series:
    num = pd.to_numeric(s, errors="coerce")
    txt = s.astype(str).str.strip().str.lower().map(SEV_TEXT)
    out = txt.copy()
    use_num = num.notna() & out.isna() & num.isin([1, 2, 3])
    if orig_name and _norm(orig_name) == "accident_severity":
        # STATS19: 1 = Fatal, 2 = Serious, 3 = Slight — шкала обратная
        num = num.map({1: 3, 2: 2, 3: 1})
    out[use_num] = num[use_num]
    return pd.to_numeric(out, errors="coerce")


def clean(df_raw: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    rows_in = len(df_raw)
    df, mapping = map_columns(df_raw)
    report = {
        "rows_in": rows_in,
        "mapping": mapping,
        "removed": {"invalid_date": 0, "duplicates": 0},
        "coords_invalid": 0,
        "rules": RULES,
        "processing_version": PROCESSING_VERSION,
    }

    for c in df.columns:
        df[c] = df[c].astype(str).str.strip()
        df.loc[df[c].isin(["", "nan", "None", "NULL", "null", "NaN"]), c] = np.nan

    # --- дата / час
    dt = _parse_dates(df["date"])
    today = pd.Timestamp.today().normalize()
    bad = dt.isna() | (dt < pd.Timestamp("1990-01-01")) | (dt > today + pd.Timedelta(days=1))
    report["removed"]["invalid_date"] = int(bad.sum())
    df = df.loc[~bad].copy()
    dt = dt.loc[~bad]

    if "time" in df.columns:
        hour = _parse_hour(df["time"])
    else:
        # если в датах вообще нет времени (всё в 00:00) — час неизвестен, не подставляем
        hour = dt.dt.hour if (dt.dt.hour != 0).any() else pd.Series(np.nan, index=dt.index)
    df["acc_hour"] = hour.astype("Int64")
    df["date"] = dt.dt.strftime("%Y-%m-%d")
    df["acc_year"] = dt.dt.year.astype("Int64")
    df["acc_month"] = dt.dt.month.astype("Int64")
    df["weekday"] = dt.dt.weekday.astype("Int64")

    # --- идентификатор и дубликаты
    before = len(df)
    if "id" in df.columns:
        df = df[~(df["id"].notna() & df.duplicated(subset=["id"], keep="first"))]
    df = df.drop_duplicates(keep="first")
    report["removed"]["duplicates"] = int(before - len(df))
    if "id" not in df.columns:
        df["id"] = np.nan
    df["id"] = df["id"].where(df["id"].notna(), [f"auto-{i}" for i in range(len(df))])

    # --- координаты
    for c in ("latitude", "longitude"):
        df[c] = pd.to_numeric(df[c], errors="coerce") if c in df.columns else np.nan
    bad_c = (
        df["latitude"].notna() | df["longitude"].notna()
    ) & (
        ~df["latitude"].between(-90, 90) | ~df["longitude"].between(-180, 180) |
        ((df["latitude"] == 0) & (df["longitude"] == 0))
    )
    report["coords_invalid"] = int(bad_c.sum())
    df.loc[bad_c | df["latitude"].isna() | df["longitude"].isna(), ["latitude", "longitude"]] = np.nan

    # --- тяжесть и числа
    if "severity" in df.columns:
        df["severity"] = _norm_severity(df["severity"], mapping.get("severity"))
    else:
        df["severity"] = np.nan
    for c in ("vehicles", "casualties"):
        if c in df.columns:
            v = pd.to_numeric(df[c], errors="coerce")
            v[v < 0] = np.nan
            df[c] = v
        else:
            df[c] = np.nan
    for c in ("region", "weather", "road_condition"):
        if c not in df.columns:
            df[c] = np.nan

    cols = ["id", "date", "acc_year", "acc_month", "weekday", "acc_hour", "latitude", "longitude",
            "region", "weather", "road_condition", "severity", "vehicles", "casualties"]
    df = df[cols].reset_index(drop=True)

    report["rows_out"] = len(df)
    report["missing"] = {c: int(df[c].isna().sum()) for c in cols}
    report["has_coordinates"] = bool(df["latitude"].notna().any())
    report["has_severity"] = bool(df["severity"].notna().any())
    report["period"] = [df["date"].min(), df["date"].max()] if len(df) else [None, None]
    if len(df) == 0:
        raise DataError("После очистки не осталось ни одной корректной записи.")
    return df, report


# ---------- сохранение ----------

def _write_records(conn, dataset_id: int, df: pd.DataFrame) -> None:
    out = df.copy()
    out.insert(0, "dataset_id", dataset_id)
    for c in ("acc_year", "acc_month", "weekday", "acc_hour", "severity", "vehicles", "casualties"):
        out[c] = out[c].astype("Float64").round().astype("Int64")
    out = out.astype(object).where(out.notna(), None)
    out.to_sql("accidents", conn, if_exists="append", index=False, chunksize=5000)


def import_file(filename: str, content: bytes, source: str = "") -> dict:
    """Полный цикл: проверка -> сохранение исходника -> очистка -> запись в БД."""
    validate_upload(filename, content)
    df_raw = read_csv_bytes(content)
    df, report = clean(df_raw)     # если упадёт — ничего не записано, старые данные целы

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe = re.sub(r"[^\w.\-]", "_", Path(filename).name)
    raw_path = RAW_DIR / f"{stamp}_{safe}"
    raw_path.write_bytes(content)

    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO datasets(name, source, raw_path, uploaded_at, processed_at, "
            "processing_version, rows_in, rows_out, report_json) VALUES (?,?,?,?,?,?,?,?,?)",
            (filename, source or "не указан", str(raw_path), datetime.now().isoformat(timespec="seconds"),
             datetime.now().isoformat(timespec="seconds"), PROCESSING_VERSION,
             report["rows_in"], report["rows_out"], json.dumps(report, ensure_ascii=False)))
        ds_id = cur.lastrowid
        _write_records(conn, ds_id, df)
    logger.info("Импорт: dataset=%s файл=%s строк %s -> %s", ds_id, safe, report["rows_in"], report["rows_out"])
    return {"dataset_id": ds_id, "report": report}


def reprocess(dataset_id: int) -> dict:
    """Повторная обработка сырого файла: сначала считаем, потом атомарно подменяем записи."""
    with get_conn() as conn:
        row = conn.execute("SELECT raw_path FROM datasets WHERE id=?", (dataset_id,)).fetchone()
    if not row:
        raise DataError("Набор данных не найден.")
    path = Path(row["raw_path"])
    if not path.exists():
        raise DataError("Исходный файл не найден на диске.")
    df, report = clean(read_csv_bytes(path.read_bytes()))
    with get_conn() as conn:
        conn.execute("DELETE FROM accidents WHERE dataset_id=?", (dataset_id,))
        _write_records(conn, dataset_id, df)
        conn.execute(
            "UPDATE datasets SET processed_at=?, processing_version=?, rows_in=?, rows_out=?, report_json=? WHERE id=?",
            (datetime.now().isoformat(timespec="seconds"), PROCESSING_VERSION, report["rows_in"],
             report["rows_out"], json.dumps(report, ensure_ascii=False), dataset_id))
    logger.info("Повторная обработка: dataset=%s строк %s -> %s", dataset_id, report["rows_in"], report["rows_out"])
    return {"dataset_id": dataset_id, "report": report}


def list_datasets() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute("SELECT id, name, source, uploaded_at, processed_at, processing_version, "
                            "rows_in, rows_out FROM datasets ORDER BY id DESC").fetchall()
    return [dict(r) for r in rows]


def get_report(dataset_id: int) -> dict | None:
    with get_conn() as conn:
        r = conn.execute("SELECT report_json FROM datasets WHERE id=?", (dataset_id,)).fetchone()
    return json.loads(r["report_json"]) if r else None
