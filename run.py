"""Консольная модель СМО. Запуск: python run.py"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "step3"))
from parking.cli import main

if __name__ == "__main__":
    # При перенаправлении вывода сохраняем русские подписи в UTF-8.
    for stream in (sys.stdout, sys.stderr):
        if not stream.isatty() and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    sys.exit(main())
