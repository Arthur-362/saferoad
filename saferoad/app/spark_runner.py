"""Запуск Spark-заданий из API (режим H2). Spark стартует отдельным процессом, чтобы не блокировать веб-сервер."""
import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from .config import BASE_DIR, RAW_DIR
from .logger import logger
from .pipeline import DataError, validate_upload

TIMEOUT_S = 3600


def _run(module: str, args: list[str]) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        res = Path(tmp) / "result.json"
        cmd = [sys.executable, "-m", module, *args, "--result", str(res)]
        logger.info("Spark: %s", " ".join(cmd[2:5]))
        try:
            proc = subprocess.run(cmd, cwd=BASE_DIR, capture_output=True, text=True, timeout=TIMEOUT_S,
                                  env={**__import__("os").environ, "SAFEROAD_BACKEND": "h2"})
        except FileNotFoundError as e:
            raise DataError("Не удалось запустить Python для Spark-задания.") from e
        except subprocess.TimeoutExpired as e:
            raise DataError("Spark-задание превысило лимит времени.") from e
        if not res.exists():
            tail = (proc.stderr or "")[-400:]
            raise DataError("Spark-задание завершилось без результата. Проверьте Java (JDK 17+). " + tail)
        out = json.loads(res.read_text(encoding="utf-8"))
    if not out.get("ok"):
        raise DataError(out.get("error", "Ошибка Spark-задания."))
    return out


def import_file(filename: str, content: bytes, source: str = "") -> dict:
    validate_upload(filename, content)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w.\-]", "_", Path(filename).name)
    raw = RAW_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{safe}"
    raw.write_bytes(content)
    try:
        return _run("bigdata.etl_spark", ["--input", str(raw), "--source", source or "не указан",
                                           "--name", filename, "--no-copy"])
    except DataError:
        raw.unlink(missing_ok=True)
        raise


def reprocess(dataset_id: int, raw_path: str) -> dict:
    if not Path(raw_path).exists():
        raise DataError("Исходный файл не найден на диске.")
    return _run("bigdata.etl_spark", ["--input", raw_path, "--dataset-id", str(dataset_id)])
