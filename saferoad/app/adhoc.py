"""Ad hoc SQL по хранилищу. Только чтение, два независимых уровня защиты:
1) строгая проверка запроса (один SELECT/WITH, без DDL/DML и файловых функций H2);
2) подключение под ролью analyst, у которой в H2 есть только SELECT на таблицы хранилища
   (таблицы accidents и datasets ей недоступны, администраторских прав нет).
Дополнительно: лимит строк и тайм-аут запроса.
"""
import datetime as dt
import decimal
import re
import sqlite3
import time

from . import db, dwh

MAX_ROWS = 1000
TIMEOUT_MS = 30_000

FORBIDDEN = re.compile(
    r"\b(insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|call|script|runscript|csvread|csvwrite|"
    r"file_read|file_write|link_schema|shutdown|set|execute|backup|checkpoint|java|alias)\b", re.I)
# обращение к служебным таблицам (слово accidents в псевдониме колонки — не нарушение)
PRIVATE = re.compile(r"(\bfrom|\bjoin)\s*(\"?public\"?\.)?\"?(accidents|datasets|ml_runs)\b|information_schema\s*\.", re.I)


class AdhocError(ValueError):
    """Понятная пользователю ошибка ad hoc запроса."""


def _strip_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", sql)


def validate(sql: str) -> str:
    s = _strip_comments(sql or "").strip().rstrip(";").strip()
    if not s:
        raise AdhocError("Введите SQL-запрос.")
    if ";" in s:
        raise AdhocError("Допускается один запрос за раз (без «;» внутри).")
    if not re.match(r"^(select|with)\b", s, re.I):
        raise AdhocError("Разрешены только запросы SELECT / WITH.")
    if PRIVATE.search(s):
        raise AdhocError("Доступны только таблицы хранилища (dim_*, fact_accident, agg_*, v_fact).")
    m = FORBIDDEN.search(s)
    if m:
        raise AdhocError(f"Слово «{m.group(0)}» в ad hoc запросах запрещено (только чтение таблиц хранилища).")
    return s


def _jsonable(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime, dt.time)):
        return v.isoformat()
    if isinstance(v, (bytes, bytearray)):
        return "<binary>"
    return v


def _conn():
    import pg8000.dbapi as pg
    try:
        return pg.connect(user=dwh.ANALYST_USER, password=dwh.ANALYST_PASSWORD, host=db.H2_HOST,
                          port=db.H2_PG_PORT, database=db.H2_DB, timeout=TIMEOUT_MS / 1000 + 15)
    except Exception as e:  # noqa: BLE001
        raise db.DbUnavailable("Не удаётся подключиться к H2 под ролью analyst. Запустите сервер H2 и постройте хранилище.") from e


def _err_text(e: Exception) -> str:
    a = e.args[0] if e.args else None
    if isinstance(a, dict):
        return str(a.get("M") or a)
    return str(e)


def _run_sqlite(s: str, max_rows: int) -> dict:
    """SQLite: база открывается только для чтения (mode=ro), а авторизатор разрешает читать лишь таблицы хранилища."""
    allowed = set(dwh.TABLES)
    conn = sqlite3.connect(f"file:{db.DB_PATH}?mode=ro", uri=True, timeout=30)

    def auth(action, a1, a2, dbname, source):
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:
            return sqlite3.SQLITE_OK if (a1 or "").lower() in allowed else sqlite3.SQLITE_DENY
        if action == sqlite3.SQLITE_FUNCTION:
            return sqlite3.SQLITE_DENY if (a2 or "").lower() in ("load_extension", "readfile", "writefile") else sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    conn.set_authorizer(auth)
    t = time.time()
    conn.set_progress_handler(lambda: 1 if time.time() - t > TIMEOUT_MS / 1000 else 0, 50_000)   # тайм-аут запроса
    try:
        try:
            cur = conn.execute(s)
            cols = [d[0] for d in (cur.description or [])]
            rows = cur.fetchmany(max_rows + 1)
        except sqlite3.Error as e:
            msg = "превышено время выполнения" if "interrupted" in str(e) else ("нет доступа к этой таблице" if "not authorized" in str(e) else str(e))
            raise AdhocError("Ошибка выполнения: " + msg[:300]) from e
        truncated = len(rows) > max_rows
        rows = [[_jsonable(v) for v in r] for r in rows[:max_rows]]
        return {"columns": cols, "rows": rows, "row_count": len(rows), "truncated": truncated,
                "seconds": round(time.time() - t, 2), "sql": s}
    finally:
        conn.close()


def run(sql: str, max_rows: int = MAX_ROWS) -> dict:
    s = validate(sql)
    if not db.IS_H2:
        return _run_sqlite(s, max_rows)
    conn = _conn()
    try:
        cur = conn.cursor()
        try:
            cur.execute(f"SET QUERY_TIMEOUT {TIMEOUT_MS}")
        except Exception:  # noqa: BLE001
            conn.rollback()
        t = time.time()
        try:
            cur.execute(s)
            cols = [d[0] for d in (cur.description or [])]
            rows = cur.fetchmany(max_rows + 1)
        except Exception as e:  # noqa: BLE001
            raise AdhocError("Ошибка выполнения: " + _err_text(e)[:300]) from e
        truncated = len(rows) > max_rows
        rows = [[_jsonable(v) for v in r] for r in rows[:max_rows]]
        return {"columns": cols, "rows": rows, "row_count": len(rows), "truncated": truncated,
                "seconds": round(time.time() - t, 2), "sql": s}
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def schema() -> list[dict]:
    """Описание доступных таблиц и колонок (то, что видит analyst)."""
    docs = {
        "v_fact": "Широкое представление: факт + все измерения (удобно для ad hoc)",
        "fact_accident": "Факты: одна строка = одно ДТП (ключи измерений, число ТС и пострадавших)",
        "dim_date": "Календарь: год, квартал, месяц, день недели, сезон, выходной",
        "dim_hour": "Час суток: часть суток, час пик",
        "dim_location": "Район и ячейка сетки ~500 м (центр ячейки)",
        "dim_weather": "Погода и состояние дороги",
        "dim_severity": "Тяжесть: 1 лёгкая, 2 тяжёлая, 3 со смертельным исходом, 0 не указана",
        "agg_month": "Агрегат: год × месяц × район × тяжесть",
        "agg_wd_hour": "Агрегат: год × район × день недели × час × тяжесть",
        "agg_weather": "Агрегат: год × район × погода × дорога × тяжесть",
        "agg_day": "Агрегат: день × район × тяжесть",
        "agg_cell": "Агрегат: год × ячейка × район × тяжесть",
        "agg_cell_slot": "Агрегат: ячейка × день недели × часть суток",
    }
    if not db.IS_H2:
        res = []
        for t, d in docs.items():
            cols = db.query(f"PRAGMA table_info({t})")
            if cols:
                res.append({"table": t, "description": d, "columns": [{"name": c["name"], "type": (c["type"] or "").lower()} for c in cols]})
        return res
    cols = db.query("SELECT table_name, column_name, data_type FROM information_schema.columns "
                    "WHERE table_schema = 'public' ORDER BY table_name, ordinal_position")
    out: dict[str, dict] = {}
    for r in cols:
        t = r["table_name"].lower()
        if t in docs:
            out.setdefault(t, {"table": t, "description": docs[t], "columns": []})["columns"].append(
                {"name": r["column_name"].lower(), "type": str(r["data_type"]).lower()})
    return [out[t] for t in docs if t in out]


EXAMPLES = [
    ("ДТП по годам и тяжести",
     "SELECT d_year, severity_label, COUNT(*) AS accidents\nFROM v_fact WHERE dataset_id = {ds}\nGROUP BY d_year, severity_label\nORDER BY d_year, severity_label"),
    ("Ночные ДТП по районам и доля тяжёлых",
     "SELECT region, COUNT(*) AS accidents,\n       ROUND(100.0 * SUM(CASE WHEN is_severe THEN 1 ELSE 0 END) / COUNT(*), 1) AS severe_pct\nFROM v_fact WHERE dataset_id = {ds} AND part_of_day = 'Ночь'\nGROUP BY region ORDER BY accidents DESC"),
    ("Час пик против остального времени",
     "SELECT is_rush_hour, COUNT(*) AS accidents, ROUND(AVG(casualties), 2) AS avg_casualties\nFROM v_fact WHERE dataset_id = {ds}\nGROUP BY is_rush_hour"),
    ("Зимой в снег и гололёд: тяжесть",
     "SELECT weather, severity_label, COUNT(*) AS accidents\nFROM v_fact\nWHERE dataset_id = {ds} AND season = 'Зима' AND weather IN ('Снег', 'Гололёд')\nGROUP BY weather, severity_label ORDER BY weather, accidents DESC"),
    ("Итоги по году и месяцу с промежуточными суммами (аналог ROLLUP)",
     "-- H2 не поддерживает ROLLUP/CUBE, поэтому итоги собираем через UNION ALL (в Spark SQL есть настоящий ROLLUP)\n"
     "SELECT d_year, d_month, SUM(n) AS cnt FROM agg_month WHERE dataset_id = {ds} GROUP BY d_year, d_month\n"
     "UNION ALL SELECT d_year, CAST(NULL AS INT), SUM(n) FROM agg_month WHERE dataset_id = {ds} GROUP BY d_year\n"
     "UNION ALL SELECT CAST(NULL AS INT), CAST(NULL AS INT), SUM(n) FROM agg_month WHERE dataset_id = {ds}\n"
     "ORDER BY 1, 2"),
    ("Скользящее среднее за 7 дней (оконная функция)",
     "SELECT d.full_date, SUM(a.n) AS accidents,\n       ROUND(AVG(SUM(a.n)) OVER (ORDER BY d.full_date ROWS BETWEEN 6 PRECEDING AND CURRENT ROW), 1) AS moving_avg_7\nFROM agg_day a JOIN dim_date d ON d.date_key = a.date_key\nWHERE a.dataset_id = {ds}\nGROUP BY d.full_date ORDER BY d.full_date DESC LIMIT 60"),
    ("Топ-10 ячеек по числу ДТП (быстро, из агрегата)",
     "SELECT ci, cj, region, SUM(n) AS accidents,\n       SUM(CASE WHEN severity_key >= 2 THEN n ELSE 0 END) AS severe\nFROM agg_cell WHERE dataset_id = {ds}\nGROUP BY ci, cj, region ORDER BY accidents DESC LIMIT 10"),
    ("Выходные и будни по часам",
     "SELECT hour_of_day, is_weekend, COUNT(*) AS accidents\nFROM v_fact WHERE dataset_id = {ds} AND hour_of_day >= 0\nGROUP BY hour_of_day, is_weekend ORDER BY hour_of_day, is_weekend"),
]
