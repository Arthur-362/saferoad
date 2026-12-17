"""ETL на Apache Spark: CSV -> очистка -> H2 (таблица ACCIDENTS).

Правила очистки те же, что в app/pipeline.py (версия PROCESSING_VERSION), но выполняются распределённо,
поэтому подходят для файлов, которые не помещаются в память pandas.

Запуск:
  python -m bigdata.etl_spark --input data/sample/bishkek_synthetic_crashes.csv --source "демо"
  python -m bigdata.etl_spark --input data/big/ --source "..."               # можно указать папку с CSV
  python -m bigdata.etl_spark --input file.csv --dataset-id 3                # повторная обработка набора
Результат (JSON) печатается в stdout последней строкой и, если задан --result, пишется в файл.
"""
import argparse
import json
import re
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

from bigdata.spark_common import JDBC_PROPS, JDBC_URL, ROOT, T_ACCIDENTS, db, spark_session  # noqa: E402
from app.config import PROCESSING_VERSION, RAW_DIR  # noqa: E402
from app.pipeline import ALIASES, REQUIRED, RULES, SEV_TEXT  # noqa: E402  (единые правила и синонимы)

ISO = ["yyyy-MM-dd HH:mm:ss", "yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd HH:mm", "yyyy-MM-dd'T'HH:mm", "yyyy-MM-dd", "yyyy-M-d"]
DAYFIRST = ["d/M/yyyy HH:mm:ss", "d/M/yyyy H:mm", "d/M/yyyy", "d.M.yyyy HH:mm:ss", "d.M.yyyy H:mm", "d.M.yyyy", "d-M-yyyy"]
MONTHFIRST = ["M/d/yyyy HH:mm:ss", "M/d/yyyy H:mm", "M/d/yyyy", "M-d-yyyy"]
TIMES = ["H:mm", "H:mm:ss", "h:mm a"]
NULLS = ["", "nan", "None", "NULL", "null", "NaN"]
OUT_COLS = ["DATASET_ID", "ID", "DATE", "ACC_YEAR", "ACC_MONTH", "WEEKDAY", "ACC_HOUR", "LATITUDE", "LONGITUDE",
            "REGION", "WEATHER", "ROAD_CONDITION", "SEVERITY", "VEHICLES", "CASUALTIES"]


class EtlError(Exception):
    pass


def _norm(c: str) -> str:
    return re.sub(r"\s+", "_", str(c).replace("\ufeff", "").strip().lower())


def sniff(path: Path):
    """Кодировка и разделитель по началу первого файла."""
    first = sorted(path.glob("*.csv"))[0] if path.is_dir() else path
    head = first.read_bytes()[:65536]
    enc = "UTF-8"
    try:
        head.decode("utf-8-sig")
    except UnicodeDecodeError:
        enc = "windows-1251"
    line = head.decode("utf-8-sig" if enc == "UTF-8" else "cp1251", errors="ignore").splitlines()[0]
    sep = max([",", ";", "\t"], key=line.count)
    return enc, sep


def ts_expr(F, col, formats):
    return F.coalesce(*[F.to_timestamp(col, f) for f in formats])


def clean_spark(spark, input_path: Path, dataset_id: int):
    from pyspark.sql import Window
    from pyspark.sql import functions as F
    from pyspark.sql import types as T

    enc, sep = sniff(input_path)
    src = str(input_path / "*.csv") if input_path.is_dir() else str(input_path)
    raw = (spark.read.option("header", True).option("encoding", enc).option("sep", sep)
           .option("inferSchema", False).option("mode", "PERMISSIVE").csv(src))
    raw = raw.toDF(*[c.replace("\ufeff", "") for c in raw.columns])

    # --- сопоставление колонок
    norm_to_orig = {_norm(c): c for c in raw.columns}
    mapping = {}
    for std, names in ALIASES.items():
        for n in names:
            if n in norm_to_orig:
                mapping[std] = norm_to_orig[n]
                break
    missing = [c for c in REQUIRED if c not in mapping]
    if missing:
        raise EtlError("Отсутствуют обязательные колонки: " + ", ".join(missing) +
                       ". Найденные колонки: " + ", ".join(raw.columns[:15]))
    cols = list(ALIASES.keys())
    df = raw.select(*[
        F.when(F.trim(F.col(f"`{mapping[c]}`")).isin(NULLS), F.lit(None)).otherwise(F.trim(F.col(f"`{mapping[c]}`"))).alias(c)
        if c in mapping else F.lit(None).cast("string").alias(c) for c in cols])
    df = df.withColumn("_rid", F.monotonically_increasing_id()).persist()
    rows_in = df.count()
    if rows_in == 0:
        raise EtlError("В файле нет строк с данными.")

    # --- дата: ISO + «день первым» или «месяц первым» — выбираем вариант с меньшим числом ошибок
    a = ts_expr(F, F.col("date"), ISO + MONTHFIRST)
    b = ts_expr(F, F.col("date"), ISO + DAYFIRST)
    na, nb = (df.agg(F.sum(F.when(a.isNull(), 1).otherwise(0)), F.sum(F.when(b.isNull(), 1).otherwise(0))).first())
    if na != nb:
        dt = a if na < nb else b
    else:
        local = df.agg(F.avg(F.when(F.col("date").rlike(r"^\s*\d{1,2}[./-]\d{1,2}[./-]\d{4}"), 1.0).otherwise(0.0))).first()[0] > 0.5
        dt = b if local else a
    df = df.withColumn("_dt", dt)
    bad = (F.col("_dt").isNull() | (F.col("_dt") < F.lit("1990-01-01").cast("timestamp")) |
           (F.col("_dt") > F.date_add(F.current_date(), 1).cast("timestamp")))
    invalid_date = df.filter(bad).count()
    df = df.filter(~bad)

    # --- час: из колонки времени, иначе из даты (если в датах вообще есть время)
    if "time" in mapping:
        hour = F.hour(ts_expr(F, F.col("time"), TIMES))
    else:
        has_time = df.agg(F.max(F.hour("_dt"))).first()[0] not in (None, 0)
        hour = F.hour("_dt") if has_time else F.lit(None).cast("int")
    df = df.withColumn("ACC_HOUR", hour.cast("int"))

    # --- дубликаты: по id (оставляем первую строку) и полные
    n0 = df.count()
    w = Window.partitionBy("id").orderBy("_rid")
    df = (df.withColumn("_rn", F.when(F.col("id").isNotNull(), F.row_number().over(w)).otherwise(F.lit(1)))
            .filter(F.col("_rn") == 1).drop("_rn"))
    df = df.dropDuplicates(cols)
    df = df.persist()
    n1 = df.count()
    duplicates = n0 - n1

    # --- id (детерминированно для строк без id)
    df = df.withColumn("ID", F.coalesce(F.col("id"), F.concat(F.lit("auto-"), F.substring(F.sha1(F.concat_ws("|", *[F.coalesce(F.col(c), F.lit("")) for c in cols])), 1, 12))))

    # --- координаты
    lat, lon = F.col("latitude").cast("double"), F.col("longitude").cast("double")
    any_c = lat.isNotNull() | lon.isNotNull()
    ok = (F.coalesce(lat.between(-90, 90), F.lit(False)) & F.coalesce(lon.between(-180, 180), F.lit(False)) &
          ~((lat == 0) & (lon == 0)))
    bad_c = any_c & ~ok
    df = df.withColumn("_badc", bad_c.cast("int"))
    valid_c = ~bad_c & lat.isNotNull() & lon.isNotNull()
    df = df.withColumn("LATITUDE", F.when(valid_c, lat)).withColumn("LONGITUDE", F.when(valid_c, lon))

    # --- тяжесть
    sev_map = F.create_map(*[x for k, v in SEV_TEXT.items() for x in (F.lit(k), F.lit(v))])
    txt = sev_map[F.lower(F.col("severity"))]
    numv = F.col("severity").cast("double")
    if "severity" in mapping and _norm(mapping["severity"]) == "accident_severity":   # STATS19: шкала обратная
        numv_fix = F.when(numv == 1, 3).when(numv == 2, 2).when(numv == 3, 1)
    else:
        numv_fix = F.when(numv.isin(1, 2, 3), numv)
    df = df.withColumn("SEVERITY", F.coalesce(txt, F.when(numv.isin(1, 2, 3), numv_fix)).cast("int"))

    # --- числа и производные поля
    for c in ("vehicles", "casualties"):
        v = F.col(c).cast("double")
        df = df.withColumn(c.upper(), F.when(v >= 0, F.round(v)).cast("int"))
    df = (df.withColumn("DATE", F.date_format("_dt", "yyyy-MM-dd"))
            .withColumn("ACC_YEAR", F.year("_dt")).withColumn("ACC_MONTH", F.month("_dt"))
            .withColumn("WEEKDAY", ((F.dayofweek("_dt") + 5) % 7).cast("int"))
            .withColumn("REGION", F.col("region")).withColumn("WEATHER", F.col("weather"))
            .withColumn("ROAD_CONDITION", F.col("road_condition"))
            .withColumn("DATASET_ID", F.lit(dataset_id).cast("long")))
    out = df.select(*OUT_COLS, "_badc").persist()

    # --- отчёт (одним проходом)
    aggs = [F.count("*").alias("rows_out"), F.sum("_badc").alias("coords_invalid"),
            F.min("DATE").alias("dmin"), F.max("DATE").alias("dmax")]
    aggs += [F.sum(F.when(F.col(c).isNull(), 1).otherwise(0)).alias("m_" + c) for c in OUT_COLS[1:]]
    r = out.agg(*aggs).first().asDict()
    if not r["rows_out"]:
        raise EtlError("После очистки не осталось ни одной корректной записи.")
    names = ["id", "date", "acc_year", "acc_month", "weekday", "acc_hour", "latitude", "longitude", "region",
             "weather", "road_condition", "severity", "vehicles", "casualties"]
    report = {
        "rows_in": rows_in, "rows_out": int(r["rows_out"]), "mapping": mapping,
        "removed": {"invalid_date": int(invalid_date), "duplicates": int(duplicates)},
        "coords_invalid": int(r["coords_invalid"] or 0), "rules": RULES,
        "processing_version": PROCESSING_VERSION, "engine": "Apache Spark",
        "missing": {n: int(r["m_" + c] or 0) for n, c in zip(names, OUT_COLS[1:])},
        "has_coordinates": int(r["m_LATITUDE"]) < int(r["rows_out"]),
        "has_severity": int(r["m_SEVERITY"]) < int(r["rows_out"]),
        "period": [r["dmin"], r["dmax"]],
    }
    return out.drop("_badc"), report


def write_h2(out_df, dataset_id: int) -> None:
    """Запись в H2 по JDBC. H2 — не распределённая СУБД, поэтому пишем в 2–4 потока небольшими пачками."""
    (out_df.toDF(*[c.lower() for c in out_df.columns]).coalesce(2).write.mode("append")
     .option("batchsize", 5000).jdbc(JDBC_URL, T_ACCIDENTS, properties=JDBC_PROPS))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="CSV-файл или папка с CSV")
    ap.add_argument("--source", default="не указан")
    ap.add_argument("--dataset-id", type=int, help="повторная обработка существующего набора")
    ap.add_argument("--result", help="путь для JSON-результата")
    ap.add_argument("--name", help="имя набора (по умолчанию — имя файла)")
    ap.add_argument("--no-copy", action="store_true", help="не копировать исходник в data/raw")
    args = ap.parse_args(argv)
    t0 = time.time()
    result = {}
    ds_id = args.dataset_id
    try:
        src = Path(args.input).resolve()
        if not src.exists():
            raise EtlError(f"Файл не найден: {src}")
        if src.is_file() and src.suffix.lower() != ".csv":
            raise EtlError(f"Неподдерживаемый формат «{src.suffix}». Нужен .csv.")
        if src.is_file() and src.stat().st_size == 0:
            raise EtlError("Файл пустой.")
        db.init_db()
        name = args.name or src.name
        now = datetime.now().isoformat(timespec="seconds")
        raw_path = src
        if not args.no_copy and src.is_file() and not ds_id:
            RAW_DIR.mkdir(parents=True, exist_ok=True)
            raw_path = RAW_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{re.sub(r'[^\w.-]', '_', src.name)}"
            shutil.copy2(src, raw_path)             # исходник хранится отдельно от очищенных данных
        spark = spark_session("SafeRoad-ETL")
        # новый набор получает id только после успешной очистки (иначе в БД не остаётся «пустых» наборов)
        with db.get_conn() as c:
            if ds_id:
                if not c.execute("SELECT id FROM datasets WHERE id=?", (ds_id,)).fetchone():
                    raise EtlError("Набор данных не найден.")
            else:
                ds_id = int(c.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM datasets").fetchone()[0])
        out_df, report = clean_spark(spark, src, ds_id)
        with db.get_conn() as c:                      # атомарная подмена: старые строки удаляются только перед записью
            c.execute("DELETE FROM accidents WHERE dataset_id=?", (ds_id,))
        write_h2(out_df, ds_id)
        report["seconds"] = round(time.time() - t0, 1)
        with db.get_conn() as c:
            if args.dataset_id:
                c.execute("UPDATE datasets SET processed_at=?, processing_version=?, rows_in=?, rows_out=?, report_json=? WHERE id=?",
                          (now, PROCESSING_VERSION, report["rows_in"], report["rows_out"], json.dumps(report, ensure_ascii=False), ds_id))
            else:
                c.execute("INSERT INTO datasets(id, name, source, raw_path, uploaded_at, processed_at, processing_version, rows_in, rows_out, report_json) "
                          "VALUES (?,?,?,?,?,?,?,?,?,?)",
                          (ds_id, name, args.source, str(raw_path), now, now, PROCESSING_VERSION, report["rows_in"],
                           report["rows_out"], json.dumps(report, ensure_ascii=False)))
        result = {"ok": True, "dataset_id": ds_id, "report": report}
        try:                                          # хранилище (звезда + агрегаты) строится автоматически
            from app import dwh
            result["dwh"] = dwh.build(ds_id)
        except Exception as e:  # noqa: BLE001      # ошибка хранилища не должна терять успешно загруженные данные
            result["dwh_error"] = f"{type(e).__name__}: {str(e)[:300]}"
    except EtlError as e:
        result = {"ok": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        result = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:500]}"}
    text = json.dumps(result, ensure_ascii=False)
    if args.result:
        Path(args.result).write_text(text, encoding="utf-8")
    print("RESULT_JSON " + text)
    return 0 if result.get("ok") else 2


if __name__ == "__main__":
    sys.exit(main())
