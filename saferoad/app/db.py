"""Слой доступа к БД.

SAFEROAD_BACKEND=sqlite (по умолчанию) — локальный файл SQLite, обработка pandas.
SAFEROAD_BACKEND=h2                  — база H2 (сервер), обработка Apache Spark (bigdata/etl_spark.py).
                                       Приложение читает H2 по PostgreSQL-протоколу H2-сервера (pg8000).
"""
import os
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pandas as pd

from .config import DB_PATH

BACKEND = os.getenv("SAFEROAD_BACKEND", "sqlite").lower()
IS_H2 = BACKEND == "h2"

H2_HOST = os.getenv("H2_HOST", "127.0.0.1")
H2_PG_PORT = int(os.getenv("H2_PG_PORT", "5435"))     # PostgreSQL-протокол (для API)
H2_TCP_PORT = int(os.getenv("H2_TCP_PORT", "9092"))   # родной протокол H2 (для Spark/JDBC)
H2_DB = os.getenv("H2_DB", "saferoad")
H2_USER = os.getenv("H2_USER", "sa")
H2_PASSWORD = os.getenv("H2_PASSWORD", "")            # учебный вариант; в реальной системе — из переменных окружения


class DbUnavailable(Exception):
    """База данных недоступна (например, не запущен сервер H2)."""


class Row(tuple):
    """Строка результата: доступ по индексу и по имени колонки, dict(row) работает."""
    def __new__(cls, names, values):
        o = super().__new__(cls, values)
        o._names = list(names)
        return o

    def keys(self):
        return list(self._names)

    def __getitem__(self, k):
        if isinstance(k, str):
            return super().__getitem__(self._names.index(k))
        return super().__getitem__(k)


class _H2Result:
    def __init__(self, cur):
        self.cur = cur
        self.description = cur.description or []
        self.columns = [d[0].lower() for d in self.description]

    def fetchall(self):
        return [Row(self.columns, r) for r in (self.cur.fetchall() if self.cur.description else [])]

    def fetchone(self):
        r = self.cur.fetchone() if self.cur.description else None
        return Row(self.columns, r) if r is not None else None

    def __iter__(self):
        return iter(self.fetchall())


def _h2_raw():
    import pg8000.dbapi as pg
    return pg.connect(user=H2_USER, password=H2_PASSWORD, host=H2_HOST, port=H2_PG_PORT, database=H2_DB, timeout=60)


class _H2Conn:
    def __init__(self, raw):
        self.raw = raw

    def execute(self, sql, params=()):
        args = list(params) if params else ()
        if args:   # pg8000 использует %s-плейсхолдеры, поэтому литеральный % (оператор остатка) экранируется
            sql = sql.replace("%", "%%").replace("?", "%s")
        try:
            cur = self.raw.cursor()
            cur.execute(sql, args)
        except (OSError, Exception) as e:  # noqa: BLE001
            if type(e).__name__ not in ("InterfaceError", "OperationalError", "BrokenPipeError", "ConnectionResetError", "ConnectionError"):
                raise
            self.raw = _h2_raw()          # соединение оборвалось (например, H2 перезапускали) — один повтор
            cur = self.raw.cursor()
            cur.execute(sql, args)
        return _H2Result(cur)

    def executescript(self, script):
        for stmt in script.split(";"):
            if stmt.strip():
                self.execute(stmt)

    def commit(self): self.raw.commit()
    def rollback(self): self.raw.rollback()
    def close(self): self.raw.close()


# Имена year / month / hour зарезервированы в H2, поэтому колонки называются acc_year / acc_month / acc_hour.
SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS datasets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL, source TEXT, raw_path TEXT NOT NULL,
    uploaded_at TEXT NOT NULL, processed_at TEXT, processing_version TEXT,
    rows_in INTEGER, rows_out INTEGER, report_json TEXT
);
CREATE TABLE IF NOT EXISTS accidents (
    dataset_id INTEGER NOT NULL, id TEXT, date TEXT NOT NULL,
    acc_year INTEGER, acc_month INTEGER, weekday INTEGER, acc_hour INTEGER,
    latitude REAL, longitude REAL,
    region TEXT, weather TEXT, road_condition TEXT,
    severity INTEGER, vehicles INTEGER, casualties INTEGER,
    FOREIGN KEY (dataset_id) REFERENCES datasets(id)
);
CREATE INDEX IF NOT EXISTS idx_acc_ds_date ON accidents(dataset_id, date);
CREATE INDEX IF NOT EXISTS idx_acc_ds_region ON accidents(dataset_id, region);
CREATE INDEX IF NOT EXISTS idx_acc_ds_weekday ON accidents(dataset_id, weekday);
CREATE INDEX IF NOT EXISTS idx_acc_ds_hour ON accidents(dataset_id, acc_hour);
CREATE INDEX IF NOT EXISTS idx_acc_ds_weather ON accidents(dataset_id, weather);
CREATE INDEX IF NOT EXISTS idx_acc_ds_severity ON accidents(dataset_id, severity);
CREATE INDEX IF NOT EXISTS idx_acc_ds_head ON accidents(dataset_id, severity, casualties, latitude);
CREATE INDEX IF NOT EXISTS idx_acc_ds_geo ON accidents(dataset_id, latitude, longitude, severity, region);
CREATE TABLE IF NOT EXISTS ml_runs (dataset_id INTEGER, engine TEXT, trained_at TEXT, metrics_json TEXT);
"""

H2_SCHEMA = """
CREATE TABLE IF NOT EXISTS datasets (
    id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    name VARCHAR NOT NULL, source VARCHAR, raw_path VARCHAR NOT NULL,
    uploaded_at VARCHAR NOT NULL, processed_at VARCHAR, processing_version VARCHAR,
    rows_in BIGINT, rows_out BIGINT, report_json VARCHAR
);
CREATE TABLE IF NOT EXISTS accidents (
    dataset_id BIGINT NOT NULL, id VARCHAR, date VARCHAR NOT NULL,
    acc_year INTEGER, acc_month INTEGER, weekday INTEGER, acc_hour INTEGER,
    latitude DOUBLE PRECISION, longitude DOUBLE PRECISION,
    region VARCHAR, weather VARCHAR, road_condition VARCHAR,
    severity INTEGER, vehicles INTEGER, casualties INTEGER
);
CREATE INDEX IF NOT EXISTS idx_acc_ds_date ON accidents(dataset_id, date);
CREATE INDEX IF NOT EXISTS idx_acc_ds_region ON accidents(dataset_id, region);
CREATE INDEX IF NOT EXISTS idx_acc_ds_weekday ON accidents(dataset_id, weekday);
CREATE INDEX IF NOT EXISTS idx_acc_ds_hour ON accidents(dataset_id, acc_hour);
CREATE INDEX IF NOT EXISTS idx_acc_ds_weather ON accidents(dataset_id, weather);
CREATE INDEX IF NOT EXISTS idx_acc_ds_severity ON accidents(dataset_id, severity);
CREATE INDEX IF NOT EXISTS idx_acc_ds_head ON accidents(dataset_id, severity, casualties, latitude);
CREATE INDEX IF NOT EXISTS idx_acc_ds_geo ON accidents(dataset_id, latitude, longitude, severity, region);
CREATE TABLE IF NOT EXISTS ml_runs (dataset_id BIGINT, engine VARCHAR, trained_at VARCHAR, metrics_json VARCHAR)
"""


_local = threading.local()


def connect():
    if IS_H2:
        c = getattr(_local, "h2", None)
        if c is None:                      # подключение к H2 стоит ~0,6 с — держим его открытым в потоке
            try:
                c = _local.h2 = _H2Conn(_h2_raw())
            except Exception as e:  # noqa: BLE001
                raise DbUnavailable(
                    f"Не удаётся подключиться к H2 ({H2_HOST}:{H2_PG_PORT}). Запустите сервер: python bigdata/h2_server.py "
                    f"(или python run_bigdata.py). Причина: {type(e).__name__}") from e
        return c
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def get_conn():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()      # ошибка не должна портить ранее загруженные данные
        except Exception:  # noqa: BLE001
            pass
        if IS_H2:
            _local.h2 = None     # после ошибки берём новое соединение
        raise
    finally:
        if not IS_H2:
            conn.close()


def init_db() -> None:
    with get_conn() as conn:
        if IS_H2:
            conn.executescript(H2_SCHEMA)
        else:
            conn.executescript(SQLITE_SCHEMA)


def query(sql: str, params=()) -> list[dict]:
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def query_df(sql: str, params=()) -> pd.DataFrame:
    """SELECT -> DataFrame (числовые колонки приводятся к числам; одинаково для SQLite и H2)."""
    with get_conn() as conn:
        res = conn.execute(sql, params)
        cols = [d[0].lower() for d in res.description]
        rows = [tuple(r) for r in res.fetchall()]
    df = pd.DataFrame(rows, columns=cols)
    for c in df.columns:
        if df[c].dtype == object:
            try:
                df[c] = pd.to_numeric(df[c])
            except (ValueError, TypeError):
                pass
    return df


_pool = ThreadPoolExecutor(max_workers=8)


def query_parallel(jobs: list[tuple[str, tuple]]) -> list[list[dict]]:
    """Несколько независимых SELECT параллельно (у каждого потока своё соединение)."""
    return list(_pool.map(lambda j: query(j[0], j[1]), jobs))
