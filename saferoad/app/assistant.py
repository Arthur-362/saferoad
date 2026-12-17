"""ИИ-ассистент: вопрос на русском -> SQL к хранилищу -> ответ с таблицей и графиком.

Режимы:
  rules — детерминированный разбор вопроса (работает без интернета и ключей, объясняет, как понял вопрос);
  llm   — генерация SQL языковой моделью Claude (нужен ANTHROPIC_API_KEY); модель получает ТОЛЬКО текст вопроса и описание
          схемы, строки данных к ней не отправляются; SQL проходит ту же проверку и выполняется под ролью analyst (только чтение);
  auto  — сначала rules, если вопрос не распознан — llm (при наличии ключа).
"""
import json
import os
import re

import httpx

from . import adhoc
from .db import query

MONTHS = {"январ": 1, "феврал": 2, "марте": 3, "март": 3, "апрел": 4, "мае": 5, "май": 5, "мая": 5, "июн": 6, "июл": 7,
          "август": 8, "сентябр": 9, "октябр": 10, "ноябр": 11, "декабр": 12}
MONTH_NAMES = ["", "январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]
SEASONS = {"зим": "Зима", "весн": "Весна", "лето": "Лето", "летом": "Лето", "осень": "Осень", "осенью": "Осень", "осенн": "Осень"}
PARTS = {"ноч": "Ночь", "утр": "Утро", "днём": "День", "днем": "День", "дневн": "День", "вечер": "Вечер"}
WEEKDAYS = [("понедельн", 0), ("вторник", 1), ("сред", 2), ("четверг", 3), ("пятниц", 4), ("суббот", 5), ("воскресень", 6)]
WEATHER = [("снег", "Снег"), ("снегопад", "Снег"), ("дожд", "Дождь"), ("туман", "Туман"), ("гололёд", "Гололёд"), ("гололед", "Гололёд"),
           ("ясн", "Ясно")]
WD_NAMES = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]

GROUPS = [  # (регулярное выражение, выражения SELECT/GROUP BY, подпись, хронологический порядок?)
    (r"по месяцам|помесячно|в каком месяце|по месяц", ["d_year", "d_month"], "по месяцам", True),
    (r"по годам|по год|каждый год", ["d_year"], "по годам", True),
    (r"по дням недели|в какой день недели|по дням", ["weekday", "weekday_name"], "по дням недели", True),
    (r"по часам|в какой час|во сколько|в какие часы", ["hour_of_day"], "по часам", True),
    (r"по районам|по регионам|в каком районе|в каком регионе|какой район|какие районы|где больше|самый опасный район|по район", ["region"], "по районам", False),
    (r"по погоде|при какой погоде|по погодным", ["weather"], "по погоде", False),
    (r"по времени суток|в какое время суток|по частям суток", ["part_of_day"], "по времени суток", False),
    (r"по сезонам|в какое время года|по времена года", ["season"], "по сезонам", False),
    (r"по тяжести|по степени тяжести", ["severity_label"], "по тяжести", False),
]

HELP = ["Сколько ДТП было ночью в 2024 году?", "ДТП по месяцам в Ленинском районе", "В каком районе больше всего ДТП зимой?",
        "Доля тяжёлых ДТП по времени суток", "Сколько пострадавших в гололёд?", "Топ 3 района по числу ДТП в час пик",
        "ДТП по дням недели в выходные", "В какой час происходит больше всего смертельных ДТП?"]


def _regions(ds: int) -> list[str]:
    return [r["region"] for r in query("SELECT DISTINCT region FROM dim_location WHERE dataset_id = ? ORDER BY region", (ds,))]


def parse(question: str, regions: list[str]) -> dict:
    q = " " + question.lower().replace("ё", "ё").strip() + " "
    plan = {"metric": "count", "group": None, "where": [], "notes": [], "order": None, "limit": None}

    # метрика
    if re.search(r"пострадав|ранен|жертв", q):
        plan["metric"] = "casualties"
    elif re.search(r"(доля|процент|%)", q) and re.search(r"тяжел|тяжёл|смертел|смертельн", q):
        plan["metric"] = "severe_pct"
    # фильтры
    years = sorted(set(int(y) for y in re.findall(r"\b(19\d{2}|20\d{2})\b", q)))
    if len(years) == 1:
        plan["where"].append(f"d_year = {years[0]}"); plan["notes"].append(f"год {years[0]}")
    elif len(years) >= 2:
        plan["where"].append(f"d_year BETWEEN {years[0]} AND {years[-1]}"); plan["notes"].append(f"годы {years[0]}–{years[-1]}")
    for stem, m in MONTHS.items():
        if re.search(rf"\b(в |за |на )?{stem}\w*", q) and stem in ("январ", "феврал", "апрел", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр") \
                or re.search(rf"\b(в|за)\s+{stem}\b", q):
            plan["where"].append(f"d_month = {m}"); plan["notes"].append(f"месяц: {MONTH_NAMES[m]}"); break
    for stem, s in SEASONS.items():
        if re.search(rf"\b{stem}\w*", q) and not (stem == "лето" and "полет" in q):
            plan["where"].append(f"season = '{s}'"); plan["notes"].append(f"сезон: {s.lower()}"); break
    if re.search(r"час[а]? пик", q):
        plan["where"].append("is_rush_hour = TRUE"); plan["notes"].append("часы пик")
    else:
        for stem, p in PARTS.items():
            if re.search(rf"\b{stem}\w*", q):
                plan["where"].append(f"part_of_day = '{p}'"); plan["notes"].append(f"время суток: {p.lower()}"); break
    if re.search(r"выходн", q):
        plan["where"].append("is_weekend = TRUE"); plan["notes"].append("выходные")
    elif re.search(r"будн", q):
        plan["where"].append("is_weekend = FALSE"); plan["notes"].append("будни")
    else:
        for stem, i in WEEKDAYS:
            if re.search(rf"\b(в|по|во)\s+{stem}\w*", q):
                plan["where"].append(f"weekday = {i}"); plan["notes"].append(f"день недели: {WD_NAMES[i]}"); break
    for stem, w in WEATHER:
        if stem in q:
            plan["where"].append(f"weather = '{w}'"); plan["notes"].append(f"погода: {w.lower()}"); break
    if re.search(r"смертел|погиб|летальн", q):
        plan["where"].append("severity_key = 3"); plan["notes"].append("со смертельным исходом")
    elif re.search(r"тяжел|тяжёл", q) and plan["metric"] != "severe_pct":
        plan["where"].append("is_severe = TRUE"); plan["notes"].append("тяжёлые и смертельные")
    elif re.search(r"\bлёгк|\bлегк", q):
        plan["where"].append("severity_key = 1"); plan["notes"].append("лёгкие")
    for r in regions:
        if r and r != "Неизвестно" and r.lower()[:6] in q:
            plan["where"].append("region = '" + r.replace("'", "''") + "'"); plan["notes"].append(f"район: {r}"); break
    # группировка
    for pat, cols, label, chrono in GROUPS:
        if re.search(pat, q):
            plan["group"] = (cols, label, chrono); break
    # превосходные степени и топ-N
    m = re.search(r"топ[\s-]*(\d+)", q)
    sup = re.search(r"больше всего|чаще всего|самый|самые|наибольш|больше всех|пик", q)
    inf = re.search(r"меньше всего|реже всего|наименьш", q)
    if m:
        plan["limit"], plan["order"] = min(int(m.group(1)), 50), "desc"
    elif sup:
        plan["order"], plan["limit"] = "desc", 3
    elif inf:
        plan["order"], plan["limit"] = "asc", 3
    if plan["group"] is None and plan["order"]:      # «в каком районе / в какой час больше всего…» без явной группировки
        if re.search(r"район|регион", q):
            plan["group"] = (["region"], "по районам", False)
        elif re.search(r"погод", q):
            plan["group"] = (["weather"], "по погоде", False)
        elif re.search(r"час", q) and not re.search(r"час[а]? пик", q.replace("в час пик", "")) or re.search(r"в какой час|во сколько", q):
            plan["group"] = (["hour_of_day"], "по часам", True)
        elif re.search(r"день|дн[яеи]", q):
            plan["group"] = (["weekday", "weekday_name"], "по дням недели", True)
        elif re.search(r"месяц", q):
            plan["group"] = (["d_month"], "по месяцам", True)
    return plan


def build_sql(ds: int, plan: dict) -> str:
    metric = {"count": "COUNT(*)", "casualties": "COALESCE(SUM(casualties), 0)",
              "severe_pct": "ROUND(100.0 * SUM(CASE WHEN is_severe THEN 1 ELSE 0 END) / COUNT(*), 1)"}[plan["metric"]]
    where = " AND ".join([f"dataset_id = {int(ds)}"] + plan["where"])
    if not plan["group"]:
        return f"SELECT {metric} AS val FROM v_fact WHERE {where}"
    cols, _, chrono = plan["group"]
    g = ", ".join(cols)
    sup = plan["order"] is not None
    order = f"val {plan['order'].upper()}" if sup else (g if chrono else "val DESC")
    limit = plan["limit"] or (60 if chrono else 20)
    return f"SELECT {g}, {metric} AS val FROM v_fact WHERE {where} GROUP BY {g} ORDER BY {order} LIMIT {int(limit)}"


METRIC_TXT = {"count": "число ДТП", "casualties": "число пострадавших", "severe_pct": "доля тяжёлых и смертельных ДТП, %"}


def _cap(t: str) -> str:
    return t[:1].upper() + t[1:]


def _fmt(v):
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return f"{v:,}".replace(",", " ") if isinstance(v, int) else str(v)


def _label(cols, row, names):
    parts = []
    for c in cols:
        v = row[names.index(c)] if c in names else None
        if c == "d_month" and isinstance(v, (int, float)):
            v = MONTH_NAMES[int(v)]
        parts.append(str(v))
    if cols[:2] == ["d_year", "d_month"]:
        return f"{parts[1]} {parts[0]}"
    if cols == ["weekday", "weekday_name"]:
        return parts[1]
    return " ".join(parts)


def _present(question: str, plan: dict, result: dict, engine: str, explain: list[str]) -> dict:
    cols, rows = result["columns"], result["rows"]
    out = {"engine": engine, "question": question, "understood": explain, "sql": result["sql"], "columns": cols, "rows": rows,
           "truncated": result["truncated"], "seconds": result["seconds"], "chart": None}
    if not rows:
        out["answer"] = "По этим условиям записей не найдено."
        return out
    metric_txt = METRIC_TXT.get(plan["metric"], "значение") if plan else "значение"
    cond = ("; ".join(plan["notes"]) if plan and plan["notes"] else "без дополнительных условий")
    if plan is None or not plan["group"]:
        v = rows[0][-1]
        out["answer"] = f"{_cap(metric_txt)}: {_fmt(v)} ({cond})."
        return out
    gcols, glabel, chrono = plan["group"]
    names = [c.lower() for c in cols]
    labels = [_label(gcols, r, names) for r in rows]
    vals = [r[names.index("val")] for r in rows]
    out["chart"] = {"kind": "line" if chrono and len(rows) > 12 else "bar", "x": labels, "y": vals, "title": f"{metric_txt} {glabel}"}
    best = max(range(len(vals)), key=lambda i: vals[i]) if plan["order"] != "asc" else min(range(len(vals)), key=lambda i: vals[i])
    word = "Минимум" if plan["order"] == "asc" else "Максимум"
    if (plan["order"] and plan["limit"] and plan["limit"] <= 5) or (not chrono and len(rows) <= 6):
        top = ", ".join(f"{l} — {_fmt(v)}" for l, v in zip(labels, vals))
        out["answer"] = f"{_cap(metric_txt)} {glabel} ({cond}): {top}."
    else:
        out["answer"] = f"{_cap(metric_txt)} {glabel} ({cond}). {word}: {labels[best]} — {_fmt(vals[best])}."
    return out


def ask_rules(ds: int, question: str) -> dict | None:
    plan = parse(question, _regions(ds))
    recognized = plan["group"] or plan["where"] or plan["metric"] != "count" or re.search(r"сколько|числ|количеств|ДТП|аварий", question, re.I)
    if not recognized or not (plan["group"] or plan["where"] or re.search(r"сколько|числ|количеств|всего", question, re.I)):
        return None
    sql = build_sql(ds, plan)
    result = adhoc.run(sql)
    explain = [f"показатель: {METRIC_TXT[plan['metric']]}"] + ([f"группировка: {plan['group'][1]}"] if plan["group"] else []) + plan["notes"]
    return _present(question, plan, result, "rules", explain)


# ---------- LLM (необязательно) ----------

SCHEMA_PROMPT = """Ты помогаешь анализировать данные о ДТП в хранилище H2. Верни ТОЛЬКО JSON вида {"sql": "...", "explanation": "..."}.
Правила: один запрос SELECT; только таблицы: v_fact, fact_accident, dim_date, dim_hour, dim_location, dim_weather, dim_severity, agg_month, agg_wd_hour, agg_weather, agg_day, agg_cell, agg_cell_slot.
Всегда фильтруй по dataset_id = {ds}. Предпочитай v_fact. Не используй ROLLUP, CUBE, GROUPING SETS, WITH. LIMIT не больше 200.
Колонки v_fact: dataset_id, accident_id, accident_date, d_year, d_quarter, d_month, month_name, weekday (0=Пн), weekday_name, is_weekend, season (Зима/Весна/Лето/Осень),
hour_of_day (-1 неизвестно), part_of_day (Ночь/Утро/День/Вечер), is_rush_hour, region, cell_id, lat, lon, weather, road_condition, severity_key (1 лёгкая, 2 тяжёлая, 3 смертельная),
severity_label, is_severe, vehicles, casualties. Значения region: {regions}."""


def llm_available() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY"))


def ask_llm(ds: int, question: str, client: httpx.Client | None = None) -> dict:
    key = os.getenv("ANTHROPIC_API_KEY")
    if not key:
        raise adhoc.AdhocError("Режим llm недоступен: не задан ANTHROPIC_API_KEY.")
    body = {"model": os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5"), "max_tokens": 700,
            "system": SCHEMA_PROMPT.replace("{ds}", str(int(ds))).replace("{regions}", ", ".join(_regions(ds))),
            "messages": [{"role": "user", "content": question[:600]}]}
    c = client or httpx.Client(timeout=40)
    try:
        r = c.post("https://api.anthropic.com/v1/messages", json=body,
                   headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        r.raise_for_status()
        text = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
    except httpx.HTTPError as e:
        raise adhoc.AdhocError(f"Не удалось обратиться к языковой модели: {type(e).__name__}") from e
    m = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        data = {}
    sql = data.get("sql")
    if not sql:
        raise adhoc.AdhocError("Модель не вернула SQL-запрос. Переформулируйте вопрос.")
    result = adhoc.run(sql)           # та же проверка + роль только для чтения
    out = {"engine": "llm", "question": question, "understood": [data.get("explanation", "")], "sql": result["sql"],
           "columns": result["columns"], "rows": result["rows"], "truncated": result["truncated"], "seconds": result["seconds"], "chart": None}
    out["answer"] = f"Запрос выполнен, строк: {result['row_count']}. {data.get('explanation', '')}".strip()
    if len(result["columns"]) == 2 and result["rows"] and isinstance(result["rows"][0][1], (int, float)):
        out["chart"] = {"kind": "bar", "x": [str(r[0]) for r in result["rows"]], "y": [r[1] for r in result["rows"]], "title": ""}
    return out


def ask(ds: int, question: str, engine: str = "auto") -> dict:
    question = (question or "").strip()
    if not question:
        raise adhoc.AdhocError("Введите вопрос.")
    if len(question) > 500:
        raise adhoc.AdhocError("Вопрос слишком длинный (до 500 символов).")
    if engine in ("auto", "rules"):
        res = ask_rules(ds, question)
        if res:
            return res
        if engine == "rules" or not llm_available():
            return {"engine": "rules", "question": question, "answer": "Не удалось понять вопрос. Попробуйте один из примеров.",
                    "understood": [], "sql": None, "columns": [], "rows": [], "chart": None, "suggestions": HELP,
                    "llm_available": llm_available()}
    return ask_llm(ds, question)
