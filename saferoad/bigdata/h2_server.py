"""Запуск сервера H2 (TCP для Spark/JDBC + PostgreSQL-протокол для API).  python bigdata/h2_server.py

Нужна Java 17+. Файлы БД: data/h2/saferoad.mv.db. Сервер принимает только локальные подключения.
"""
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JAR = ROOT / "bigdata" / "lib" / "h2.jar"
BASE = ROOT / "data" / "h2"


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def start(tcp_port: int = 9092, pg_port: int = 5435, wait: bool = True) -> subprocess.Popen | None:
    if port_open(pg_port):
        print(f"H2 уже запущен (порт {pg_port}).")
        return None
    BASE.mkdir(parents=True, exist_ok=True)
    cmd = ["java", "-cp", str(JAR), "org.h2.tools.Server", "-tcp", "-tcpPort", str(tcp_port),
           "-pg", "-pgPort", str(pg_port), "-baseDir", str(BASE), "-ifNotExists"]
    try:
        proc = subprocess.Popen(cmd)
    except FileNotFoundError:
        sys.exit("Java не найдена. Установите JDK 17+ и проверьте команду `java -version`.")
    if wait:
        for _ in range(40):
            if port_open(pg_port):
                break
            time.sleep(0.25)
        else:
            proc.terminate()
            sys.exit("H2 не запустился за 10 секунд.")
    return proc


if __name__ == "__main__":
    p = start()
    if p:
        print("H2 запущен: tcp://localhost:9092, pg://localhost:5435. Остановка: Ctrl+C")
        try:
            p.wait()
        except KeyboardInterrupt:
            p.terminate()
