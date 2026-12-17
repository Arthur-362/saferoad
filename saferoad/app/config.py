"""Настройки и пути проекта."""
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
RAW_DIR = DATA_DIR / "raw"          # исходные файлы хранятся отдельно от очищенных данных
MODEL_DIR = DATA_DIR / "models"
SAMPLE_CSV = DATA_DIR / "sample" / "bishkek_synthetic_crashes.csv"
DB_PATH = DATA_DIR / "saferoad.db"
LOG_PATH = DATA_DIR / "saferoad.log"

PROCESSING_VERSION = "1.0"          # версия правил очистки (пишется в метаданные набора)
MAX_UPLOAD_MB = 50
ALLOWED_EXT = {".csv"}

SEVERITY_LABELS = {1: "Лёгкая", 2: "Тяжёлая", 3: "Со смертельным исходом"}
WEEKDAY_LABELS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]

for d in (RAW_DIR, MODEL_DIR):
    d.mkdir(parents=True, exist_ok=True)
