"""Общее для Spark-заданий: сессия, JDBC-параметры, доступ к H2 с драйвера."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ["SAFEROAD_BACKEND"] = "h2"          # задания всегда работают с H2
os.environ.setdefault("PYSPARK_PYTHON", sys.executable)

from app import db  # noqa: E402

JAR = str(ROOT / "bigdata" / "lib" / "h2.jar")
# PG-сервер H2 открывает БД в режиме нижнего регистра; JDBC-подключение обязано использовать те же настройки
JDBC_URL = f"jdbc:h2:tcp://localhost:{db.H2_TCP_PORT}/{db.H2_DB};DATABASE_TO_LOWER=TRUE;CASE_INSENSITIVE_IDENTIFIERS=TRUE"
JDBC_PROPS = {"user": db.H2_USER, "password": db.H2_PASSWORD, "driver": "org.h2.Driver"}


def spark_session(app_name: str):
    from pyspark.sql import SparkSession
    spark = (SparkSession.builder.appName(app_name)
             .master(os.getenv("SPARK_MASTER", "local[*]"))
             .config("spark.jars", JAR)
             .config("spark.driver.extraClassPath", JAR)
             .config("spark.driver.memory", os.getenv("SPARK_DRIVER_MEMORY", "2g"))
             .config("spark.sql.shuffle.partitions", os.getenv("SPARK_SHUFFLE_PARTITIONS", "8"))
             .config("spark.sql.ansi.enabled", "false")                 # неверные значения -> NULL, а не ошибка
             .config("spark.sql.legacy.timeParserPolicy", "CORRECTED")
             .config("spark.ui.enabled", "false")
             .getOrCreate())
    spark.sparkContext.setLogLevel("ERROR")
    return spark

T_ACCIDENTS = "accidents"
