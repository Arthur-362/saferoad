"""Хранилище данных (Data Warehouse) в H2.

Звёздная схема:
    fact_accident ── dim_date, dim_hour, dim_location, dim_weather, dim_severity
Плюс предрассчитанные агрегаты agg_* (материализованные срезы OLAP) — по ним дашборды отвечают за доли секунды.
Представление v_fact разворачивает звезду в одну широкую таблицу для ad hoc запросов.

Слой «сырых» очищенных записей — таблица accidents (её наполняет Spark ETL). Хранилище строится из неё командой build().
Построение идемпотентно: данные набора пересоздаются целиком.
"""
import math
import os
import time
from datetime import datetime

from . import db
from .logger import logger

CELL_M = 500                       # размер ячейки сетки зон, метров
ANALYST_USER = os.getenv("H2_ANALYST_USER", "analyst")
ANALYST_PASSWORD = os.getenv("H2_ANALYST_PASSWORD", "analyst")   # учебное значение; в реальной системе — из секретов

MONTHS = ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"]
WEEKDAYS = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]

TABLES = ["dim_date", "dim_hour", "dim_severity", "dim_location", "dim_weather", "fact_accident",
          "agg_month", "agg_wd_hour", "agg_weather", "agg_day", "agg_cell", "agg_cell_slot", "v_fact"]

DDL = """
CREATE TABLE IF NOT EXISTS dim_date (
    date_key INT PRIMARY KEY, full_date DATE NOT NULL, d_year INT, d_quarter INT, d_month INT, month_name VARCHAR,
    d_week INT, weekday INT, weekday_name VARCHAR, is_weekend BOOLEAN, season VARCHAR);
CREATE TABLE IF NOT EXISTS dim_hour (hour_key INT PRIMARY KEY, part_of_day VARCHAR, is_rush_hour BOOLEAN);
CREATE TABLE IF NOT EXISTS dim_severity (severity_key INT PRIMARY KEY, severity_label VARCHAR, is_severe BOOLEAN);
CREATE TABLE IF NOT EXISTS dim_location (
    location_key BIGINT PRIMARY KEY, dataset_id BIGINT NOT NULL, region VARCHAR, ci INT, cj INT,
    cell_id VARCHAR, lat DOUBLE PRECISION, lon DOUBLE PRECISION);
CREATE INDEX IF NOT EXISTS idx_dimloc_lookup ON dim_location(dataset_id, region, ci, cj);
CREATE TABLE IF NOT EXISTS dim_weather (
    weather_key BIGINT PRIMARY KEY, dataset_id BIGINT NOT NULL, weather VARCHAR, road_condition VARCHAR);
CREATE INDEX IF NOT EXISTS idx_dimw_lookup ON dim_weather(dataset_id, weather, road_condition);
CREATE TABLE IF NOT EXISTS fact_accident (
    dataset_id BIGINT NOT NULL, accident_id VARCHAR, date_key INT, hour_key INT, location_key BIGINT,
    weather_key BIGINT, severity_key INT, vehicles INT, casualties INT);
CREATE INDEX IF NOT EXISTS idx_fact_ds ON fact_accident(dataset_id, date_key);
CREATE TABLE IF NOT EXISTS agg_month (dataset_id BIGINT, d_year INT, d_month INT, region VARCHAR, severity_key INT, n BIGINT, casualties BIGINT);
CREATE INDEX IF NOT EXISTS idx_aggm ON agg_month(dataset_id, d_year);
CREATE TABLE IF NOT EXISTS agg_wd_hour (dataset_id BIGINT, d_year INT, region VARCHAR, weekday INT, hour_key INT, severity_key INT, n BIGINT);
CREATE INDEX IF NOT EXISTS idx_aggwh ON agg_wd_hour(dataset_id, d_year);
CREATE TABLE IF NOT EXISTS agg_weather (dataset_id BIGINT, d_year INT, region VARCHAR, weather VARCHAR, road_condition VARCHAR, severity_key INT, n BIGINT);
CREATE INDEX IF NOT EXISTS idx_aggw ON agg_weather(dataset_id, d_year);
CREATE TABLE IF NOT EXISTS agg_day (dataset_id BIGINT, date_key INT, region VARCHAR, severity_key INT, n BIGINT, casualties BIGINT);
CREATE INDEX IF NOT EXISTS idx_aggd ON agg_day(dataset_id, date_key);
CREATE TABLE IF NOT EXISTS agg_cell (dataset_id BIGINT, d_year INT, ci INT, cj INT, region VARCHAR, severity_key INT, n BIGINT, sum_lat DOUBLE PRECISION, sum_lon DOUBLE PRECISION);
CREATE INDEX IF NOT EXISTS idx_aggc ON agg_cell(dataset_id, d_year);
CREATE TABLE IF NOT EXISTS agg_cell_slot (dataset_id BIGINT, ci INT, cj INT, region VARCHAR, weekday INT, part_of_day VARCHAR, n BIGINT, severe BIGINT, sum_lat DOUBLE PRECISION, sum_lon DOUBLE PRECISION);
CREATE INDEX IF NOT EXISTS idx_aggcs ON agg_cell_slot(dataset_id, weekday, part_of_day);
CREATE TABLE IF NOT EXISTS dwh_meta (dataset_id BIGINT PRIMARY KEY, built_at VARCHAR, cell_m INT, dlat DOUBLE PRECISION, dlon DOUBLE PRECISION, fact_rows BIGINT, seconds DOUBLE PRECISION);
CREATE VIEW v_fact AS
SELECT f.dataset_id, f.accident_id, d.full_date AS accident_date, d.d_year, d.d_quarter, d.d_month, d.month_name,
       d.weekday, d.weekday_name, d.is_weekend, d.season, f.hour_key AS hour_of_day, h.part_of_day, h.is_rush_hour,
       l.region, l.cell_id, l.lat, l.lon, w.weather, w.road_condition,
       s.severity_key, s.severity_label, s.is_severe, f.vehicles, f.casualties
FROM fact_accident f
JOIN dim_date d ON d.date_key = f.date_key
JOIN dim_hour h ON h.hour_key = f.hour_key
JOIN dim_location l ON l.location_key = f.location_key
JOIN dim_weather w ON w.weather_key = f.weather_key
JOIN dim_severity s ON s.severity_key = f.severity_key
"""

_CASE_MONTH = "CASE m " + " ".join(f"WHEN {i + 1} THEN '{n}'" for i, n in enumerate(MONTHS)) + " END"
_CASE_WD = "CASE wd " + " ".join(f"WHEN {i} THEN '{n}'" for i, n in enumerate(WEEKDAYS)) + " END"

STATIC_DIMS = [
    f"""INSERT INTO dim_date
        SELECT CAST(FORMATDATETIME(d, 'yyyyMMdd') AS INT), d, EXTRACT(YEAR FROM d), EXTRACT(QUARTER FROM d), m,
               {_CASE_MONTH}, EXTRACT(ISO_WEEK FROM d), wd, {_CASE_WD}, wd >= 5,
               CASE WHEN m IN (12, 1, 2) THEN 'Зима' WHEN m IN (3, 4, 5) THEN 'Весна' WHEN m IN (6, 7, 8) THEN 'Лето' ELSE 'Осень' END
        FROM (SELECT d, EXTRACT(MONTH FROM d) AS m, EXTRACT(ISO_DAY_OF_WEEK FROM d) - 1 AS wd
              FROM (SELECT DATEADD('DAY', k, DATE '1990-01-01') AS d FROM SYSTEM_RANGE(0, 17000) r(k)) t0) t1""",
    """INSERT INTO dim_hour SELECT k, CASE WHEN k < 6 THEN 'Ночь' WHEN k < 12 THEN 'Утро' WHEN k < 18 THEN 'День' ELSE 'Вечер' END,
        k IN (7, 8, 9, 17, 18, 19) FROM SYSTEM_RANGE(0, 23) r(k)""",
    "INSERT INTO dim_hour VALUES (-1, 'Неизвестно', FALSE)",
    "INSERT INTO dim_severity VALUES (0, 'Не указана', FALSE)",
    "INSERT INTO dim_severity VALUES (1, 'Лёгкая', FALSE)",
    "INSERT INTO dim_severity VALUES (2, 'Тяжёлая', TRUE)",
    "INSERT INTO dim_severity VALUES (3, 'Со смертельным исходом', TRUE)",
]

PER_DATASET = ["fact_accident", "dim_location", "dim_weather", "agg_month", "agg_wd_hour", "agg_weather",
               "agg_day", "agg_cell", "agg_cell_slot", "dwh_meta"]


def _exec(c, sql: str, params=()):
    return c.execute(sql, params)


def _concat(*parts: str) -> str:
    return " || ".join(parts) if not db.IS_H2 else "CONCAT(" + ", ".join(parts) + ")"


def _static_dim_rows():
    """Статические измерения для SQLite (в H2 они заполняются SQL-ом из SYSTEM_RANGE)."""
    import datetime as dt
    season = {12: "Зима", 1: "Зима", 2: "Зима", 3: "Весна", 4: "Весна", 5: "Весна", 6: "Лето", 7: "Лето", 8: "Лето"}
    dates, d = [], dt.date(1990, 1, 1)
    for _ in range(17001):
        wd = d.weekday()
        dates.append((int(d.strftime("%Y%m%d")), d.isoformat(), d.year, (d.month - 1) // 3 + 1, d.month, MONTHS[d.month - 1],
                      d.isocalendar()[1], wd, WEEKDAYS[wd], int(wd >= 5), season.get(d.month, "Осень")))
        d += dt.timedelta(days=1)
    part = lambda h: "Ночь" if h < 6 else "Утро" if h < 12 else "День" if h < 18 else "Вечер"  # noqa: E731
    hours = [(h, part(h), int(h in (7, 8, 9, 17, 18, 19))) for h in range(24)] + [(-1, "Неизвестно", 0)]
    sev = [(0, "Не указана", 0), (1, "Лёгкая", 0), (2, "Тяжёлая", 1), (3, "Со смертельным исходом", 1)]
    return dates, hours, sev


def init_schema() -> None:
    """Таблицы хранилища, статические измерения и (в H2) роль только для чтения для ad hoc запросов."""
    with db.get_conn() as c:
        if not db.IS_H2:
            c.execute("DROP VIEW IF EXISTS v_fact")             # в SQLite нет CREATE OR REPLACE VIEW
        c.executescript(DDL if not db.IS_H2 else DDL.replace("CREATE VIEW v_fact", "CREATE OR REPLACE VIEW v_fact"))
        if _exec(c, "SELECT COUNT(*) FROM dim_date").fetchone()[0] == 0:
            if db.IS_H2:
                for stmt in STATIC_DIMS:
                    _exec(c, stmt)
            else:
                dates, hours, sev = _static_dim_rows()
                c.executemany("INSERT INTO dim_date VALUES (?,?,?,?,?,?,?,?,?,?,?)", dates)
                c.executemany("INSERT INTO dim_hour VALUES (?,?,?)", hours)
                c.executemany("INSERT INTO dim_severity VALUES (?,?,?)", sev)
    init_security()


def init_security() -> None:
    """Аналитик видит только хранилище и только читает: ни accidents, ни datasets, ни записи."""
    if not db.IS_H2:        # в SQLite защита ad hoc — режим «только чтение» + авторизатор таблиц (app/adhoc.py)
        return
    with db.get_conn() as c:
        _exec(c, f"CREATE USER IF NOT EXISTS {ANALYST_USER} PASSWORD '{ANALYST_PASSWORD}'")
        for t in TABLES:
            _exec(c, f"GRANT SELECT ON {t} TO {ANALYST_USER}")


def _grid(c, dataset_id: int):
    r = _exec(c, "SELECT AVG(latitude) FROM accidents WHERE dataset_id=?", (dataset_id,)).fetchone()[0]
    lat0 = float(r) if r is not None else 42.87
    dlat = CELL_M / 111_320.0
    dlon = dlat / max(math.cos(math.radians(lat0)), 0.01)
    return dlat, dlon


def build(dataset_id: int) -> dict:
    """Строит хранилище для набора: измерения -> факты -> агрегаты. Возвращает отчёт со временем этапов."""
    t0 = time.time()
    init_schema()
    steps: dict[str, float] = {}
    d = int(dataset_id)

    def step(name, c, sql, params=()):
        t = time.time()
        _exec(c, sql, params)
        steps[name] = round(time.time() - t, 2)

    with db.get_conn() as c:
        if not _exec(c, "SELECT 1 FROM accidents WHERE dataset_id=? LIMIT 1", (d,)).fetchone():
            raise ValueError("В наборе нет записей — хранилище строить не из чего.")
        dlat, dlon = _grid(c, d)
        for t in PER_DATASET:       # идемпотентность: набор пересоздаётся целиком
            _exec(c, f"DELETE FROM {t} WHERE dataset_id=?", (d,))
        _exec(c, "DROP TABLE IF EXISTS tmp_base")
        step("stage", c, f"""CREATE {'LOCAL TEMPORARY' if db.IS_H2 else 'TEMP'} TABLE tmp_base AS
            SELECT id, date, acc_year, acc_month, weekday, severity, vehicles, casualties, latitude, longitude,
                   COALESCE(region, 'Неизвестно') AS reg,
                   CASE WHEN latitude IS NULL THEN -1 ELSE CAST((latitude + 90.0) / {dlat!r} AS INTEGER) END AS ci,
                   CASE WHEN latitude IS NULL THEN -1 ELSE CAST((longitude + 180.0) / {dlon!r} AS INTEGER) END AS cj,
                   CAST(REPLACE(date, '-', '') AS INTEGER) AS dkey,
                   COALESCE(acc_hour, -1) AS hk, COALESCE(severity, 0) AS sk,
                   COALESCE(weather, 'Неизвестно') AS w, COALESCE(road_condition, 'Неизвестно') AS rc
            FROM accidents WHERE dataset_id = {d}""")
        loc_id = _concat("ci", "'_'", "cj")
        base_loc = _exec(c, "SELECT COALESCE(MAX(location_key), 0) FROM dim_location").fetchone()[0]
        base_w = _exec(c, "SELECT COALESCE(MAX(weather_key), 0) FROM dim_weather").fetchone()[0]
        step("dim_location", c, f"""INSERT INTO dim_location(location_key, dataset_id, region, ci, cj, cell_id, lat, lon)
            SELECT ROW_NUMBER() OVER (ORDER BY reg, ci, cj) + {int(base_loc)}, {d}, reg, ci, cj,
                   CASE WHEN ci < 0 THEN 'без координат' ELSE {loc_id} END, AVG(latitude), AVG(longitude)
            FROM tmp_base GROUP BY reg, ci, cj""")
        step("dim_weather", c, f"""INSERT INTO dim_weather(weather_key, dataset_id, weather, road_condition)
            SELECT ROW_NUMBER() OVER (ORDER BY w, rc) + {int(base_w)}, {d}, w, rc FROM tmp_base GROUP BY w, rc""")
        step("fact_accident", c, f"""INSERT INTO fact_accident
            SELECT {d}, b.id, b.dkey, b.hk, l.location_key, x.weather_key, b.sk, b.vehicles, b.casualties
            FROM tmp_base b
            JOIN dim_location l ON l.dataset_id = {d} AND l.region = b.reg AND l.ci = b.ci AND l.cj = b.cj
            JOIN dim_weather x ON x.dataset_id = {d} AND x.weather = b.w AND x.road_condition = b.rc""")
        step("agg_month", c, f"""INSERT INTO agg_month SELECT {d}, acc_year, acc_month, reg, sk, COUNT(*), COALESCE(SUM(casualties), 0)
            FROM tmp_base GROUP BY acc_year, acc_month, reg, sk""")
        step("agg_wd_hour", c, f"""INSERT INTO agg_wd_hour SELECT {d}, acc_year, reg, weekday, hk, sk, COUNT(*)
            FROM tmp_base GROUP BY acc_year, reg, weekday, hk, sk""")
        step("agg_weather", c, f"""INSERT INTO agg_weather SELECT {d}, acc_year, reg, w, rc, sk, COUNT(*)
            FROM tmp_base GROUP BY acc_year, reg, w, rc, sk""")
        step("agg_day", c, f"""INSERT INTO agg_day SELECT {d}, dkey, reg, sk, COUNT(*), COALESCE(SUM(casualties), 0)
            FROM tmp_base GROUP BY dkey, reg, sk""")
        step("agg_cell", c, f"""INSERT INTO agg_cell SELECT {d}, acc_year, ci, cj, reg, sk, COUNT(*), SUM(latitude), SUM(longitude)
            FROM tmp_base WHERE ci >= 0 GROUP BY acc_year, ci, cj, reg, sk""")
        step("agg_cell_slot", c, f"""INSERT INTO agg_cell_slot
            SELECT {d}, ci, cj, reg, weekday, part, COUNT(*), SUM(CASE WHEN sk >= 2 THEN 1 ELSE 0 END), SUM(latitude), SUM(longitude)
            FROM (SELECT ci, cj, reg, weekday, sk, latitude, longitude,
                         CASE WHEN hk < 0 THEN 'Неизвестно' WHEN hk < 6 THEN 'Ночь' WHEN hk < 12 THEN 'Утро'
                              WHEN hk < 18 THEN 'День' ELSE 'Вечер' END AS part
                  FROM tmp_base WHERE ci >= 0) z
            GROUP BY ci, cj, reg, weekday, part""")
        _exec(c, "DROP TABLE IF EXISTS tmp_base")
        n_fact = _exec(c, "SELECT COUNT(*) FROM fact_accident WHERE dataset_id=?", (d,)).fetchone()[0]
        n_acc = _exec(c, "SELECT COUNT(*) FROM accidents WHERE dataset_id=?", (d,)).fetchone()[0]
        if n_fact != n_acc:        # контроль целостности: ни одна запись не должна потеряться на соединениях
            raise RuntimeError(f"Хранилище: в факте {n_fact} строк, в accidents {n_acc}.")
        total = round(time.time() - t0, 1)
        _exec(c, "INSERT INTO dwh_meta VALUES (?,?,?,?,?,?,?)",
              (d, datetime.now().isoformat(timespec="seconds"), CELL_M, dlat, dlon, int(n_fact), total))
    logger.info("DWH построено: dataset=%s фактов=%s за %.1f с", d, n_fact, total)
    return {"dataset_id": d, "fact_rows": int(n_fact), "seconds": total, "steps": steps}


def status(dataset_id: int | None = None) -> dict:
    with db.get_conn() as c:
        try:
            tabs = {t: int(_exec(c, f"SELECT COUNT(*) FROM {t}").fetchone()[0]) for t in TABLES if t != "v_fact"}
            metas = [dict(r) for r in _exec(c, "SELECT dataset_id, built_at, cell_m, fact_rows, seconds FROM dwh_meta ORDER BY dataset_id").fetchall()]
        except Exception:  # noqa: BLE001  (хранилище ещё не создано)
            return {"initialized": False, "tables": {}, "datasets": []}
    return {"initialized": True, "tables": tabs, "datasets": metas,
            "built": dataset_id is None or any(m["dataset_id"] == dataset_id for m in metas)}


def is_built(dataset_id: int) -> bool:
    try:
        return bool(db.query("SELECT 1 FROM dwh_meta WHERE dataset_id=?", (dataset_id,)))
    except Exception:  # noqa: BLE001
        return False
