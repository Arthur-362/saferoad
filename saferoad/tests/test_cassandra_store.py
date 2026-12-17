"""Cassandra без сервера: проверяем схему CQL, ключи разделов, порядок параметров и поведение при недоступности."""
import datetime as dt

import pytest

from app import cassandra_store as cs


def test_schema_has_query_driven_tables_with_partition_keys():
    stmts = "\n".join(cs.schema_statements("saferoad"))
    assert "PRIMARY KEY ((dataset_id, region, ym), event_ts, accident_id)" in stmts
    assert "CLUSTERING ORDER BY (event_ts DESC, accident_id ASC)" in stmts
    assert "PRIMARY KEY ((dataset_id, region), day)" in stmts
    assert stmts.count("IF NOT EXISTS") == 4                    # keyspace + 3 таблицы — повторный запуск безопасен


def test_keyspace_name_is_validated():
    with pytest.raises(ValueError):
        cs.schema_statements("bad; DROP KEYSPACE x")


def test_month_ranges_cover_year_boundary(monkeypatch):
    monkeypatch.setattr(cs.db, "query", lambda sql, p=(): [{"y": 2024, "m": 12}, {"y": 2025, "m": 1}])
    assert cs.month_ranges(1) == [("2024-12", "2024-12-01", "2025-01-01"), ("2025-01", "2025-01-01", "2025-02-01")]


def test_event_rows_shape_and_defaults(monkeypatch):
    rows = [{"id": "a1", "date": "2025-03-05", "acc_hour": 18, "region": "Ленинский", "severity": 2, "vehicles": 2, "casualties": 1,
             "weather": "Снег", "road_condition": "Снег/лёд", "latitude": 42.8, "longitude": 74.6},
            {"id": "a2", "date": "2025-03-06", "acc_hour": None, "region": None, "severity": None, "vehicles": None, "casualties": None,
             "weather": None, "road_condition": None, "latitude": None, "longitude": None}]
    monkeypatch.setattr(cs.db, "query", lambda sql, p=(): rows)
    out = list(cs.event_rows(1, "2025-03-01", "2025-04-01"))
    assert out[0] == (1, "Ленинский", "2025-03", dt.datetime(2025, 3, 5, 18), "a1", 2, 2, 1, "Снег", "Снег/лёд", 42.8, 74.6)
    assert out[1][1] == "Неизвестно" and out[1][3] == dt.datetime(2025, 3, 6, 0)   # нет часа -> 00:00, нет района -> «Неизвестно»
    assert len(out[0]) == 12                                      # столько же, сколько плейсхолдеров в INSERT


class FakeSession:
    def __init__(self):
        self.prepared, self.executed = [], []

    def prepare(self, q):
        self.prepared.append(q)
        return q

    def execute(self, q, params=None):
        self.executed.append((q, params))


def test_load_writes_events_daily_and_log(monkeypatch):
    sess, written = FakeSession(), []
    monkeypatch.setattr(cs, "month_ranges", lambda ds: [("2025-03", "2025-03-01", "2025-04-01")])
    monkeypatch.setattr(cs, "event_rows", lambda ds, a, b: iter([(ds, "R", "2025-03", dt.datetime(2025, 3, 1), "x", 1, 1, 0, None, None, None, None)] * 3))
    monkeypatch.setattr(cs, "daily_rows", lambda ds: iter([(ds, "R", dt.date(2025, 3, 1), 3, 1, 2)]))
    monkeypatch.setattr(cs, "_execute_many", lambda s, stmt, rows, c=64: written.append((stmt, len(rows))))
    res = cs.load(5, session=sess)
    assert res == {"dataset_id": 5, "events": 3, "daily_rows": 1}
    assert [w[1] for w in written] == [3, 1]
    assert "accidents_by_region_month" in written[0][0] and "daily_stats_by_region" in written[1][0]
    assert any("CREATE TABLE" in q for q, _ in sess.executed) and "load_log" in sess.executed[-1][0]


def test_feed_validates_month_and_uses_partition_key(monkeypatch):
    with pytest.raises(ValueError):
        cs.feed(1, "R", "2025/03")
    captured = {}

    class Row:
        event_ts = dt.datetime(2025, 3, 1, 18); accident_id = "x"; severity = 2; vehicles = 1; casualties = 0
        weather = "Снег"; road_condition = "Лёд"; latitude = 1.0; longitude = 2.0

    class S:
        def execute(self, q, params):
            captured["q"], captured["p"] = q, params
            return [Row()]

    out = cs.feed(3, "Ленинский", "2025-03", 9999, session=S())
    assert captured["p"] == (3, "Ленинский", "2025-03") and "LIMIT 200" in captured["q"]      # лимит ограничен
    assert "WHERE dataset_id = %s AND region = %s AND ym = %s" in captured["q"]           # запрос строго по ключу раздела
    assert out[0]["event_ts"].startswith("2025-03-01T18")


def test_status_when_cassandra_down(monkeypatch):
    monkeypatch.setattr(cs, "connect", lambda: (_ for _ in ()).throw(cs.CassandraUnavailable("нет связи")))
    st = cs.status()
    assert st["available"] is False and "нет связи" in st["message"]
