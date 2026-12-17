"""Ad hoc запросы на Spark SQL поверх хранилища H2 (распределённый движок, полный SQL: ROLLUP, CUBE, окна, CTE).

  python -m bigdata.spark_sql "SELECT d_year, COUNT(*) FROM v_fact WHERE dataset_id = {ds} GROUP BY d_year"
  python -m bigdata.spark_sql --file adhoc/rollup_year_month.sql --out result.csv
  python -m bigdata.spark_sql --list

Доступны таблицы: fact_accident, dim_date, dim_hour, dim_location, dim_weather, dim_severity, agg_*, а также v_fact
(та же широкая «звезда», что и в H2, но собранная Spark). В тексте запроса {ds} заменяется на id набора.
Для сравнения: в H2 (экран «Ad hoc SQL») нет ROLLUP/CUBE/GROUPING SETS — здесь они есть.
"""
import argparse
import sys
import time
from pathlib import Path

from bigdata.spark_common import JDBC_PROPS, JDBC_URL, ROOT, db, spark_session

DIMS = ["dim_date", "dim_hour", "dim_location", "dim_weather", "dim_severity"]
AGGS = ["agg_month", "agg_wd_hour", "agg_weather", "agg_day", "agg_cell", "agg_cell_slot"]

V_FACT = """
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


def register(spark, dataset_id: int) -> None:
    def read(t, where=None):
        sub = f"(SELECT * FROM {t} WHERE {where}) x" if where else t
        spark.read.jdbc(JDBC_URL, sub, properties=JDBC_PROPS).createOrReplaceTempView(t)
    # факты читаем параллельно по диапазону ключа даты (4 партиции) и только нужный набор
    rng = db.query("SELECT MIN(date_key) AS a, MAX(date_key) AS b FROM fact_accident WHERE dataset_id = ?", (dataset_id,))[0]
    if rng["a"] is None:
        raise SystemExit("В хранилище нет фактов для этого набора. Постройте хранилище (python -m bigdata.build_dwh).")
    spark.read.jdbc(JDBC_URL, f"(SELECT * FROM fact_accident WHERE dataset_id = {int(dataset_id)}) f", column="date_key",
                    lowerBound=int(rng["a"]), upperBound=int(rng["b"]), numPartitions=4,
                    properties=JDBC_PROPS).createOrReplaceTempView("fact_accident")
    for t in DIMS:
        read(t, f"dataset_id = {int(dataset_id)}" if t in ("dim_location", "dim_weather") else None)
    for t in AGGS:
        read(t, f"dataset_id = {int(dataset_id)}")
    spark.sql(V_FACT).createOrReplaceTempView("v_fact")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sql", nargs="?", help="текст запроса")
    ap.add_argument("--file", help="файл с запросом (.sql)")
    ap.add_argument("--dataset-id", type=int)
    ap.add_argument("--limit", type=int, default=50, help="сколько строк показать")
    ap.add_argument("--out", help="сохранить полный результат в CSV")
    ap.add_argument("--list", action="store_true", help="показать готовые запросы из папки adhoc/")
    a = ap.parse_args(argv)
    if a.list:
        for f in sorted((ROOT / "adhoc").glob("*.sql")):
            print(f"adhoc/{f.name}: {f.read_text(encoding='utf-8').splitlines()[0]}")
        return 0
    text = Path(a.file).read_text(encoding="utf-8") if a.file else a.sql
    if not text:
        ap.error("нужен текст запроса или --file")
    ds = a.dataset_id or int(db.query("SELECT MAX(id) AS m FROM datasets")[0]["m"])
    query = text.replace("{ds}", str(ds)).strip().rstrip(";")
    spark = spark_session("SafeRoad-SparkSQL")
    t = time.time()
    register(spark, ds)
    df = spark.sql(query)
    if a.out:
        df.toPandas().to_csv(a.out, index=False, encoding="utf-8-sig")
        print(f"Сохранено: {a.out}")
    rows = df.limit(a.limit).collect()
    print(" | ".join(df.columns))
    for r in rows:
        print(" | ".join("NULL" if v is None else str(v) for v in r))
    print(f"\n(показано {len(rows)} строк, {time.time() - t:.1f} с, движок Spark SQL)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
