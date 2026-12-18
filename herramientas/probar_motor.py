"""Prueba el motor real (tu sesión de Claude Code): calidad y tiempos, frío y precalentado."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from prompt_tuner import formato  # noqa: E402
from prompt_tuner.motor import Motor  # noqa: E402

BORRADORES = [
    "arreglame el bug del login que no anda, fijate",
    "explicame como funciona dlp en netskope",
]

m = Motor()
print("exe:", m.exe)
m.precalentar()
time.sleep(8)  # dar tiempo a que arranque el proceso precalentado
for b in BORRADORES:
    t0 = time.monotonic()
    primero = [None]

    def avance(t):
        if primero[0] is None:
            primero[0] = time.monotonic() - t0

    crudo = m.mejorar(b, al_avanzar=avance)
    r = formato.parsear(crudo)
    print(f"\n--- {b!r}  (primer texto {primero[0] or 0:.1f} s, total {time.monotonic() - t0:.1f} s)")
    print(r.prompt)
    print("faltaba:", r.faltaba)
    print("preguntas:", [(p.texto, p.opciones) for p in r.preguntas])
    time.sleep(6)
m.cerrar()
