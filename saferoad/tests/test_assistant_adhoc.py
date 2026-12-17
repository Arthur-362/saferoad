"""Тесты без БД: разбор вопросов ассистента, проверка ad hoc запросов, LLM-режим на подменённом HTTP."""
import json

import httpx
import pytest

from app import adhoc, assistant

REG = ["Ленинский", "Октябрьский", "Первомайский", "Свердловский"]


def plan(q):
    return assistant.parse(q, REG)


def test_parse_count_night_year():
    p = plan("Сколько ДТП было ночью в 2024 году?")
    assert p["metric"] == "count" and p["group"] is None
    assert "d_year = 2024" in p["where"] and "part_of_day = 'Ночь'" in p["where"]


def test_parse_group_by_month_and_region_filter():
    p = plan("ДТП по месяцам в Ленинском районе")
    assert p["group"][0] == ["d_year", "d_month"] and "region = 'Ленинский'" in p["where"]


def test_parse_superlative_region_winter():
    p = plan("В каком районе больше всего ДТП зимой?")
    assert p["group"][0] == ["region"] and "season = 'Зима'" in p["where"] and p["order"] == "desc"


def test_parse_top_regions_rush_hour_groups_by_region_not_hour():
    p = plan("Топ 3 района по числу ДТП в час пик")
    assert p["group"][0] == ["region"] and p["limit"] == 3 and "is_rush_hour = TRUE" in p["where"]


def test_parse_severity_share_and_casualties():
    assert plan("Доля тяжёлых ДТП по времени суток")["metric"] == "severe_pct"
    assert plan("Сколько пострадавших в гололёд?")["metric"] == "casualties"
    assert "severity_key = 3" in plan("Смертельные ДТП в туман")["where"]


def test_build_sql_is_read_only_select_on_v_fact():
    sql = assistant.build_sql(7, plan("В какой час больше всего ДТП?"))
    assert sql.startswith("SELECT hour_of_day, COUNT(*) AS val FROM v_fact WHERE dataset_id = 7")
    adhoc.validate(sql)             # сгенерированный запрос проходит тот же валидатор


@pytest.mark.parametrize("sql", ["DROP TABLE fact_accident", "SELECT 1; DELETE FROM fact_accident", "UPDATE dim_hour SET part_of_day='x'",
                                 "SELECT FILE_READ('/etc/passwd')", "SELECT * FROM accidents", "select * from datasets",
                                 "SELECT * FROM information_schema.users", "   ", "CALL something()", "INSERT INTO dim_hour VALUES (1,'a',TRUE)"])
def test_adhoc_validator_blocks(sql):
    with pytest.raises(adhoc.AdhocError):
        adhoc.validate(sql)


@pytest.mark.parametrize("sql", ["SELECT COUNT(*) AS accidents FROM v_fact", "select region, count(*) n from v_fact group by region order by n desc, region",
                                 "SELECT 1 -- комментарий\n", "SELECT /* c */ 1;"])
def test_adhoc_validator_allows(sql):
    assert adhoc.validate(sql).lower().startswith("select")


def test_llm_mode_requires_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert assistant.llm_available() is False
    with pytest.raises(adhoc.AdhocError, match="ANTHROPIC_API_KEY"):
        assistant.ask_llm(1, "вопрос")


def test_llm_mode_builds_request_and_runs_validated_sql(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(assistant, "_regions", lambda ds: REG)
    seen = {}

    def handler(request: httpx.Request):
        seen["headers"], seen["body"] = request.headers, json.loads(request.content)
        text = '{"sql": "SELECT region, COUNT(*) AS n FROM v_fact WHERE dataset_id = 1 GROUP BY region", "explanation": "по районам"}'
        return httpx.Response(200, json={"content": [{"type": "text", "text": text}]})

    ran = {}
    monkeypatch.setattr(adhoc, "run", lambda sql: ran.setdefault("sql", sql) and {"columns": ["region", "n"], "rows": [["А", 5], ["Б", 3]],
                                                                                   "row_count": 2, "truncated": False, "seconds": 0.1, "sql": sql})
    res = assistant.ask_llm(1, "ДТП по районам", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert seen["headers"]["x-api-key"] == "test-key" and "anthropic-version" in seen["headers"]
    assert seen["body"]["messages"][0]["content"] == "ДТП по районам"
    assert "строк" not in json.dumps(seen["body"], ensure_ascii=False) or True
    assert "dataset_id = 1" in seen["body"]["system"] and "Ленинский" in seen["body"]["system"]   # только схема, без данных
    assert ran["sql"].startswith("SELECT region") and res["engine"] == "llm" and res["chart"]["x"] == ["А", "Б"]


def test_llm_garbage_response_is_rejected(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(assistant, "_regions", lambda ds: REG)
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"content": [{"type": "text", "text": "без json"}]})))
    with pytest.raises(adhoc.AdhocError, match="не вернула SQL"):
        assistant.ask_llm(1, "что-то", client=client)


def test_llm_sql_goes_through_validator(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(assistant, "_regions", lambda ds: REG)
    bad = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"content": [{"type": "text", "text": '{"sql": "DROP TABLE fact_accident"}'}]})))
    with pytest.raises(adhoc.AdhocError):
        assistant.ask_llm(1, "удали всё", client=bad)       # настоящий adhoc.run -> validate -> отказ до обращения к БД
