"""Полный режим: H2 (сервер) + Apache Spark (ETL, MLlib, Spark SQL) + хранилище данных + дашборды + ИИ.   python run_bigdata.py

1) запускает сервер H2 (если ещё не запущен);
2) если в H2 нет данных — загружает демонстрационный CSV через Spark-конвейер и строит хранилище (первый запуск ≈ 1 мин);
3) стартует веб-приложение на http://127.0.0.1:8000 в режиме SAFEROAD_BACKEND=h2.
Требования: Java 17+ (для H2 и Spark), pip install -r requirements-bigdata.txt
"""
import os
import subprocess
import sys

os.environ["SAFEROAD_BACKEND"] = "h2"

from bigdata import h2_server  # noqa: E402
from app import config, db, dwh  # noqa: E402


def main() -> None:
    h2 = h2_server.start()
    try:
        db.init_db()
        dwh.init_schema()            # таблицы хранилища и роль analyst (только чтение) для ad hoc
        for row in db.query("SELECT id FROM datasets ORDER BY id"):
            if not dwh.is_built(row["id"]):
                print(f"Строю хранилище для набора {row['id']}…")
                dwh.build(row["id"])
        if not db.query("SELECT id FROM datasets"):
            print("В H2 нет данных — загружаю демо-набор через Apache Spark (это займёт около минуты)…")
            r = subprocess.run([sys.executable, "-m", "bigdata.etl_spark", "--input", str(config.SAMPLE_CSV),
                                "--source", "Синтетический демонстрационный набор (scripts/generate_sample_data.py)"])
            if r.returncode != 0:
                print("Не удалось загрузить демо-набор. Проверьте Java (java -version). Приложение запустится без данных.")
        import uvicorn
        uvicorn.run("app.main:app", host="127.0.0.1", port=8000)
    finally:
        if h2:
            h2.terminate()


if __name__ == "__main__":
    main()
