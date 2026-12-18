"""Arranque: `python -m prompt_tuner` (o pythonw para que no abra consola)."""
import ctypes
import logging
import sys
from logging.handlers import RotatingFileHandler

from .app import DATOS, App, cargar_config
from . import ventanas


def main():
    DATOS.mkdir(parents=True, exist_ok=True)
    # El registro guarda tiempos y errores, nunca el texto de tus prompts.
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[RotatingFileHandler(DATOS / "prompt-tuner.log", maxBytes=500_000, backupCount=2,
                                      encoding="utf-8")],
    )
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # nitidez en pantallas con escala
    except Exception:  # noqa: BLE001
        pass
    if not ventanas.instancia_unica():
        logging.info("ya hay un Prompt Tuner corriendo")
        sys.exit(0)
    App(cargar_config()).correr()


if __name__ == "__main__":
    main()
