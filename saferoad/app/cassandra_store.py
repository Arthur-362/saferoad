"""Apache Cassandra: быстрый доступ к потоку ДТП и дневным рядам по ключу раздела.

Зачем Cassandra, если есть H2: хранилище H2 отвечает на аналитические вопросы (агрегаты, соединения), а Cassandra —
на запросы вида «последние ДТП в районе X за месяц Y» и «ряд по дням для района X» за миллисекунды при любом объёме,
потому что данные раскладываются по разделам (partition) под конкретные запросы и масштабируются горизонтально.

Модель данных (запрос -> таблица, а не «сущность -> таблица»):
  accidents_by_region_month  PK ((dataset_id, region, ym), event_ts DESC, accident_id)   — лента событий
  daily_stats_by_region      PK ((dataset_id, region), day DESC)                          — ряд по дням
  load_log                   PK (dataset_id)                                              — метаданные загрузки
Размер раздела ограничен «районом × месяцем» (десятки тысяч строк), поэтому «широких» разделов не образуется.

Подключение: CASSANDRA_HOSTS (через запятую), CASSANDRA_PORT, CASSANDRA_KEYSPACE, CASSANDRA_USER / CASSANDRA_PASSWORD.
"""
import datetime as dt
import os
import re
from collections.abc import Iterator

from . import db
from .logger import logger

KEYSPACE = os.getenv("CASSANDRA_KEYSPACE", "saferoad")
_KS_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,47}$")


class CassandraUnavailable(Exception):
    """Cassandra недоступна или не установлен драйвер."""


def schema_statements(keyspace: str = KEYSPACE, replication: int = 1) -> list[str]:
    if not _KS_RE.match(keyspace):
        raise ValueError("Недопустимое имя keyspace.")
    return [
        f"CREATE KEYSPACE IF NOT EXISTS {keyspace} WITH replication = {{'class': 'SimpleStrategy', 'replication_factor': {int(replication)}}}",
        f"""CREATE TABLE IF NOT EXISTS {keyspace}.accidents_by_region_month (
            dataset_id int, region text, ym text, event_ts timestamp, accident_id text,
            severity int, vehicles int, casualties int, weather text, road_condition text, latitude double, longitude double,
            PRIMARY KEY ((dataset_id, region, ym), event_ts, accident_id)
        ) WITH CLUSTERING ORDER BY (event_ts DESC, accident_id ASC)""",
        f"""CREATE TABLE IF NOT EXISTS {keyspace}.daily_stats_by_region (
            dataset_id int, region text, day date, accidents int, severe int, casualties int,
            PRIMARY KEY ((dataset_id, region), day)
        ) WITH CLUSTERING ORDER BY (day DESC)""",
        f"""CREATE TABLE IF NOT EXISTS {keyspace}.load_log (
            dataset_id int PRIMARY KEY, loaded_at timestamp, events bigint, daily_rows bigint)""",
    ]


def connect():
    """Возвращает (cluster, session). Драйвер подключается лениво, чтобы приложение работало и без Cassandra."""
    try:
        from cassandra.auth import PlainTextAuthProvider
        from cassandra.cluster import Cluster
    except ImportError as e:
        raise CassandraUnavailable("Не установлен драйвер: pip install cassandra-driver") from e
    hosts = [h.strip() for h in os.getenv("CASSANDRA_HOSTS", "127.0.0.1").split(",") if h.strip()]
    auth = None
    if os.getenv("CASSANDRA_USER"):
        auth = PlainTextAuthProvider(os.getenv("CASSANDRA_USER"), os.getenv("CASSANDRA_PASSWORD", ""))
    try:
        cluster = Cluster(hosts, port=int(os.getenv("CASSANDRA_PORT", "9042")), auth_provider=auth, connect_timeout=4,
                          protocol_version=4)
        return cluster, cluster.connect()
    except Exception as e:  # noqa: BLE001
        raise CassandraUnavailable(
            f"Cassandra недоступна ({','.join(hosts)}). Запустите: docker compose up -d cassandra (подождите ~1 мин). "
            f"Причина: {type(e).__name__}") from e


def init_schema(session, keyspace: str = KEYSPACE) -> None:
    for stmt in schema_statements(keyspace):
        session.execute(stmt)


# ---------- загрузка из хранилища ----------

def month_ranges(dataset_id: int) -> list[tuple[str, str, str]]:
    """Список (ym, первый день, первый день следующего месяца): читаем из H2 по месяцам, чтобы не держать всё в памяти."""
    rows = db.query("SELECT DISTINCT d_year AS y, d_month AS m FROM agg_month WHERE dataset_id = ? ORDER BY d_year, d_month", (dataset_id,))
    out = []
    for r in rows:
        y, m = int(r["y"]), int(r["m"])
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        out.append((f"{y:04d}-{m:02d}", f"{y:04d}-{m:02d}-01", f"{ny:04d}-{nm:02d}-01"))
    return out


def event_rows(dataset_id: int, start: str, end: str) -> Iterator[tuple]:
    rows = db.query(
        "SELECT id, date, acc_hour, region, severity, vehicles, casualties, weather, road_condition, latitude, longitude "
        "FROM accidents WHERE dataset_id = ? AND date >= ? AND date < ?", (dataset_id, start, end))
    for r in rows:
        day = dt.date.fromisoformat(r["date"])
        hour = int(r["acc_hour"]) if r["acc_hour"] is not None else 0
        ts = dt.datetime(day.year, day.month, day.day, hour)
        yield (dataset_id, r["region"] or "Неизвестно", r["date"][:7], ts, str(r["id"]),
               r["severity"], r["vehicles"], r["casualties"], r["weather"], r["road_condition"], r["latitude"], r["longitude"])


def daily_rows(dataset_id: int) -> Iterator[tuple]:
    rows = db.query(
        "SELECT date_key, region, SUM(n) AS n, SUM(CASE WHEN severity_key >= 2 THEN n ELSE 0 END) AS sev, SUM(casualties) AS cas "
        "FROM agg_day WHERE dataset_id = ? GROUP BY date_key, region", (dataset_id,))
    for r in rows:
        k = str(int(r["date_key"]))
        yield (dataset_id, r["region"], dt.date(int(k[:4]), int(k[4:6]), int(k[6:])), int(r["n"]), int(r["sev"]), int(r["cas"] or 0))


def _execute_many(session, stmt, rows: list, concurrency: int = 64) -> None:
    """Параллельная запись пачки строк (асинхронные запросы драйвера); первая ошибка прерывает загрузку."""
    from cassandra.concurrent import execute_concurrent_with_args
    for ok, res in execute_concurrent_with_args(session, stmt, rows, concurrency=concurrency, raise_on_first_error=False):
        if not ok:
            raise RuntimeError(f"Ошибка записи в Cassandra: {res}")


def load(dataset_id: int, session=None, keyspace: str = KEYSPACE, concurrency: int = 64) -> dict:
    """Переносит набор из H2 в Cassandra. Повторный запуск идемпотентен (те же ключи — те же строки перезаписываются)."""
    own = session is None
    cluster = None
    if own:
        cluster, session = connect()
    try:
        init_schema(session, keyspace)
        ins_e = session.prepare(
            f"INSERT INTO {keyspace}.accidents_by_region_month (dataset_id, region, ym, event_ts, accident_id, severity, vehicles, casualties, "
            f"weather, road_condition, latitude, longitude) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)")
        ins_d = session.prepare(
            f"INSERT INTO {keyspace}.daily_stats_by_region (dataset_id, region, day, accidents, severe, casualties) VALUES (?,?,?,?,?,?)")
        events = 0
        for ym, start, end in month_ranges(dataset_id):
            batch = list(event_rows(dataset_id, start, end))
            _execute_many(session, ins_e, batch, concurrency)
            events += len(batch)
        daily = list(daily_rows(dataset_id))
        _execute_many(session, ins_d, daily, concurrency)
        session.execute(f"INSERT INTO {keyspace}.load_log (dataset_id, loaded_at, events, daily_rows) VALUES (%s, %s, %s, %s)",
                        (dataset_id, dt.datetime.now(), events, len(daily)))
        logger.info("Cassandra: dataset=%s событий=%s дневных строк=%s", dataset_id, events, len(daily))
        return {"dataset_id": dataset_id, "events": events, "daily_rows": len(daily)}
    finally:
        if own and cluster:
            cluster.shutdown()


# ---------- чтение (запросы строго по ключу раздела) ----------

def _with_session(fn):
    cluster, session = connect()
    try:
        return fn(session)
    finally:
        cluster.shutdown()


def status(dataset_id: int | None = None) -> dict:
    def go(s):
        rows = list(s.execute(f"SELECT dataset_id, loaded_at, events, daily_rows FROM {KEYSPACE}.load_log"))
        return {"available": True, "keyspace": KEYSPACE,
                "loaded": [{"dataset_id": r.dataset_id, "loaded_at": r.loaded_at.isoformat(timespec="seconds"),
                            "events": r.events, "daily_rows": r.daily_rows} for r in rows]}
    try:
        return _with_session(go)
    except CassandraUnavailable as e:
        return {"available": False, "message": str(e), "loaded": []}
    except Exception as e:  # noqa: BLE001  (keyspace ещё не создан и т.п.)
        return {"available": True, "keyspace": KEYSPACE, "loaded": [], "message": f"Данные ещё не загружены ({type(e).__name__})."}


def feed(dataset_id: int, region: str, ym: str, limit: int = 20, session=None) -> list[dict]:
    if not re.match(r"^\d{4}-\d{2}$", ym or ""):
        raise ValueError("Месяц должен быть в формате ГГГГ-ММ.")
    limit = max(1, min(int(limit), 200))
    q = (f"SELECT event_ts, accident_id, severity, vehicles, casualties, weather, road_condition, latitude, longitude "
         f"FROM {KEYSPACE}.accidents_by_region_month WHERE dataset_id = %s AND region = %s AND ym = %s LIMIT {limit}")
    def go(s):
        return [{"event_ts": r.event_ts.isoformat(timespec="minutes"), "accident_id": r.accident_id, "severity": r.severity,
                 "vehicles": r.vehicles, "casualties": r.casualties, "weather": r.weather, "road_condition": r.road_condition,
                 "latitude": r.latitude, "longitude": r.longitude} for r in s.execute(q, (dataset_id, region, ym))]
    return go(session) if session else _with_session(go)


def daily(dataset_id: int, region: str, limit: int = 90, session=None) -> list[dict]:
    limit = max(1, min(int(limit), 1000))
    q = (f"SELECT day, accidents, severe, casualties FROM {KEYSPACE}.daily_stats_by_region "
         f"WHERE dataset_id = %s AND region = %s LIMIT {limit}")
    def go(s):
        return [{"day": str(r.day), "accidents": r.accidents, "severe": r.severe, "casualties": r.casualties}
                for r in s.execute(q, (dataset_id, region))]
    return go(session) if session else _with_session(go)
