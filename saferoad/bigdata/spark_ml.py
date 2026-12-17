"""Spark MLlib: распределённое обучение классификатора тяжёлых ДТП на данных из H2.

  python -m bigdata.spark_ml [--dataset-id N]

Методика та же, что в app/ml.py: разбиение по времени 80/20, базовая линия, precision/recall/F1/ROC-AUC,
число пострадавших не используется (утечка). Результат сохраняется в таблицу ML_RUNS (engine = 'spark-mllib').
"""
import argparse
import json
from datetime import datetime

from bigdata.spark_common import JDBC_PROPS, JDBC_URL, T_ACCIDENTS, db, spark_session


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", type=int)
    args = ap.parse_args()
    from pyspark.ml import Pipeline
    from pyspark.ml.classification import LogisticRegression
    from pyspark.ml.evaluation import BinaryClassificationEvaluator
    from pyspark.ml.feature import Imputer, OneHotEncoder, StringIndexer, VectorAssembler
    from pyspark.sql import functions as F

    ds_id = args.dataset_id or int(db.query("SELECT MAX(id) AS m FROM datasets")[0]["m"])
    spark = spark_session("SafeRoad-ML")
    df = (spark.read.jdbc(JDBC_URL, T_ACCIDENTS, properties=JDBC_PROPS)
          .filter((F.col("dataset_id") == ds_id) & F.col("severity").isNotNull()))
    df = df.select("date", F.col("acc_hour").cast("string").alias("hour"), F.col("weekday").cast("string").alias("weekday"),
                   F.col("acc_month").cast("string").alias("month"), "region", "weather", "road_condition",
                   F.col("vehicles").cast("double").alias("vehicles"),
                   (F.col("severity") >= 2).cast("double").alias("label")).fillna("unknown")
    n = df.count()
    if n < 300:
        print("RESULT_JSON " + json.dumps({"ok": False, "error": f"Нужно хотя бы 300 записей с тяжестью (есть {n})."}, ensure_ascii=False))
        return 2

    ts = F.unix_timestamp("date", "yyyy-MM-dd")
    df = df.withColumn("ts", ts)
    cut = df.approxQuantile("ts", [0.8], 0.001)[0]                    # разбиение по времени, а не случайное
    train, test = df.filter(F.col("ts") <= cut), df.filter(F.col("ts") > cut)
    pos = train.filter("label = 1").count() / max(train.count(), 1)
    train = train.withColumn("w", F.when(F.col("label") == 1, 0.5 / pos).otherwise(0.5 / (1 - pos)))  # class_weight=balanced

    cats = ["hour", "weekday", "month", "region", "weather", "road_condition"]
    stages = [StringIndexer(inputCol=c, outputCol=c + "_i", handleInvalid="keep") for c in cats]
    stages += [OneHotEncoder(inputCols=[c + "_i" for c in cats], outputCols=[c + "_v" for c in cats], handleInvalid="keep"),
               Imputer(inputCols=["vehicles"], outputCols=["vehicles_f"], strategy="median"),
               VectorAssembler(inputCols=[c + "_v" for c in cats] + ["vehicles_f"], outputCol="features"),
               LogisticRegression(featuresCol="features", labelCol="label", weightCol="w", maxIter=100)]
    model = Pipeline(stages=stages).fit(train)
    pred = model.transform(test).persist()

    auc = BinaryClassificationEvaluator(labelCol="label", metricName="areaUnderROC").evaluate(pred)
    c = {r["k"]: r["n"] for r in pred.groupBy(F.concat_ws("", F.col("label").cast("int"), F.col("prediction").cast("int")).alias("k")).agg(F.count("*").alias("n")).collect()}
    tn, fp, fn, tp = (c.get(k, 0) for k in ("00", "01", "10", "11"))
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    base_acc = (tn + fp) / max(tn + fp + fn + tp, 1)
    metrics = {
        "dataset_id": ds_id, "engine": "Spark MLlib (LogisticRegression)", "trained_at": datetime.now().isoformat(timespec="seconds"),
        "n_total": n, "n_test": int(tn + fp + fn + tp), "split": "по времени: первые ~80% дат — обучение, остальное — тест",
        "model": {"precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4), "roc_auc": round(auc, 4),
                  "accuracy": round((tn + tp) / max(tn + fp + fn + tp, 1), 4)},
        "baseline": {"precision": 0.0, "recall": 0.0, "f1": 0.0, "roc_auc": 0.5, "accuracy": round(base_acc, 4)},
        "confusion": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
    }
    with db.get_conn() as conn:
        conn.execute("DELETE FROM ml_runs WHERE dataset_id=? AND engine=?", (ds_id, "spark-mllib"))
        conn.execute("INSERT INTO ml_runs(dataset_id, engine, trained_at, metrics_json) VALUES (?,?,?,?)",
                     (ds_id, "spark-mllib", metrics["trained_at"], json.dumps(metrics, ensure_ascii=False)))
    print("RESULT_JSON " + json.dumps({"ok": True, **metrics}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
