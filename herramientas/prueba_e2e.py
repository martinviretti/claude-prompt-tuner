"""Prueba de punta a punta de la mecánica con un motor simulado.

Abre una ventana de prueba, aprieta Ctrl+Space, espera el popup y prueba:
cambiar de versión, responder una pregunta (ajuste), el aviso de huecos y el pegado.
"""
import ctypes
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
os.environ["PROMPT_TUNER_PRUEBA_TITULO"] = "Objetivo-PromptTuner"

from PIL import ImageGrab  # noqa: E402

from prompt_tuner import app as app_mod, contexto, ventanas  # noqa: E402

PRIMERA = """<<<ENTENDI>>>
Querés que se arregle el 401 al volver a entrar con la sesión vencida.
<<<PROMPT>>>
Arreglá el 401 que aparece al volver a entrar con la sesión vencida, en [archivo del login]. Terminado = el test test_login_ok pasa.
<<<ALTERNATIVA>>>
Primero un plan
---
Antes de tocar código, revisá el flujo de login y proponeme un plan para arreglar el 401. Esperá mi OK.
<<<FALTABA>>>
- Faltaba cómo verificar
<<<PREGUNTAS>>>
? ¿Dónde ves el error? | En el navegador | En los tests
"""
AJUSTE = """<<<ENTENDI>>>
Querés que se arregle el 401 que ves en los tests.
<<<PROMPT>>>
Arreglá el 401 que aparece en los tests al volver a entrar con la sesión vencida. Terminado = test_login_ok pasa.
<<<ALTERNATIVA>>>
ninguna
<<<FALTABA>>>
- Faltaba dónde se ve el error
<<<PREGUNTAS>>>
ninguna
"""
ESPERADO = "Arreglá el 401 que aparece en los tests al volver a entrar con la sesión vencida. Terminado = test_login_ok pasa."


class MotorFalso:
    def __init__(self, *a, **k):
        self.pedidos = []

    def precalentar(self):
        pass

    def cerrar(self):
        pass

    def mejorar(self, borrador, contexto="", respuestas=None, al_avanzar=None, cancelado=None, **kw):
        self.pedidos.append({"borrador": borrador, "respuestas": respuestas, "contexto": contexto, **kw})
        crudo = AJUSTE if kw.get("modo") == "ajustar" else PRIMERA
        for i in range(0, len(crudo), 14):
            if cancelado and cancelado():
                return crudo[:i]
            if al_avanzar:
                al_avanzar(crudo[: i + 14])
            time.sleep(0.06)  # lento a propósito: para ver que se puede pegar antes del final
        return crudo


# Dos sesiones empatadas (ambiguas): el popup tiene que preguntar de cuál tomar el contexto.
SES_A = contexto.Candidata("local_a", "a", "Login nuevo", "C:/p/login", 1000, 9)
SES_B = contexto.Candidata("local_b", "b", "Tablero", "C:/p/tablero", 1000, 5)
contexto.candidatas = lambda *a, **k: contexto.Eleccion([SES_A, SES_B], SES_A, True)
contexto.texto_de = lambda c, *a, **k: f"CTX-{c.cli}" if c else ""


app_mod.Motor = MotorFalso
captura = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.gettempdir()) / "e2e.png"
salida = Path(tempfile.gettempdir()) / "prompt_tuner_objetivo.txt"
salida.unlink(missing_ok=True)
resultado = {"ok": False, "detalle": ""}


def esperar(cond, timeout=8, msg="tiempo agotado"):
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        if cond():
            return
        time.sleep(0.1)
    raise AssertionError(msg)


def piloto(a: app_mod.App):
    js = lambda c: a.popup.win.evaluate_js(c)  # noqa: E731
    try:
        hwnd = 0
        fin = time.monotonic() + 8
        while not hwnd and time.monotonic() < fin:
            hwnd = ctypes.windll.user32.FindWindowW(None, "Objetivo-PromptTuner")
            time.sleep(0.1)
        assert hwnd, "no apareció la ventana de prueba"
        time.sleep(0.5)
        ventanas.traer_al_frente(hwnd)
        time.sleep(0.4)
        assert ventanas.es_la_de_adelante(hwnd), "la ventana de prueba no quedó al frente"
        assert a.popup._listo.wait(20), "el popup no cargó"
        # Registra si "pegar" quedó habilitado mientras todavía estaba trabajando.
        js("const f = window.promptTuner.promptListo; window.promptTuner.promptListo = function (...x) {"
           " f.apply(this, x); window.__pegarAntes = st.trabajando && !document.getElementById('btnPegar').disabled; }")
        texto_antes = ventanas.leer_portapapeles()
        ventanas.escribir_portapapeles("PORTAPAPELES-ORIGINAL")
        time.sleep(0.3)
        ventanas.combinacion("ctrl", "space")

        esperar(lambda: a.motor.pedidos, msg="no se pidió la mejora")
        assert "login" in a.motor.pedidos[0]["borrador"]
        assert a.motor.pedidos[0]["contexto"] == "CTX-a", a.motor.pedidos[0]["contexto"]
        # Se puede pegar en cuanto la versión recomendada está completa, antes del final.
        esperar(lambda: js("window.__pegarAntes === true"), timeout=6, msg="no habilitó pegar antes de terminar")
        # Selector de conversación: visible y abierto porque es ambigua.
        assert js("!document.getElementById('ctx').hidden && !document.getElementById('ctxLista').hidden"), \
            "no apareció el selector de conversación"
        esperar(lambda: js("st.versiones.length") == 2, msg="no aparecieron las 2 versiones")
        js("document.querySelector('#ctxLista .chip[data-id=\"local_b\"]').click()")
        esperar(lambda: len(a.motor.pedidos) >= 2, timeout=5, msg="elegir otra conversación no rehizo el pedido")
        assert a.motor.pedidos[1]["contexto"] == "CTX-b", a.motor.pedidos[1]["contexto"]
        assert js("document.getElementById('ctxLista').hidden"), "el selector no se cerró"
        esperar(lambda: js("!st.trabajando && st.versiones.length === 2"), msg="no volvió el resultado")
        esperar(lambda: js("st.versiones.length") == 2, msg="no aparecieron las 2 versiones")
        assert "Querés" in js("document.getElementById('entendi').textContent"), "falta 'entendí'"
        assert js("document.querySelectorAll('#texto .hueco').length") == 1, "el hueco no está resaltado"
        time.sleep(0.4)
        ImageGrab.grab(bbox=ventanas.rect_de(a.popup._hwnd), all_screens=True).save(captura)

        # Cambiar a la alternativa y volver.
        ventanas.combinacion("ctrl", "2") if False else js("elegirVersion(1)")
        assert "plan" in js("textoActual()"), "no cambió a la alternativa"
        js("elegirVersion(0)")

        # Responder la pregunta: debe ajustar la versión actual.
        js("document.querySelector('#preguntas .chip').click()")
        esperar(lambda: len(a.motor.pedidos) >= 3, timeout=5, msg="no se mandó la respuesta")
        p2 = a.motor.pedidos[2]
        assert p2.get("modo") == "ajustar" and "401" in p2.get("base", ""), f"ajuste mal armado: {p2}"
        assert p2["respuestas"] == [("¿Dónde ves el error?", "En el navegador")], p2["respuestas"]
        esperar(lambda: js("st.versiones.length === 1 && !st.trabajando"), msg="no llegó el ajuste")

        # Pegar (el ajuste no tiene huecos): Enter pega directo.
        assert ventanas.es_la_de_adelante(a.popup._hwnd), "el popup no tiene el foco"
        ventanas.combinacion("enter")
        time.sleep(1.5)
        pegado = salida.read_text(encoding="utf-8")
        assert pegado.strip() == ESPERADO, f"pegado distinto: {pegado!r}"
        porta = ventanas.leer_portapapeles()
        assert porta == "PORTAPAPELES-ORIGINAL", f"portapapeles no restaurado: {porta!r}"
        ventanas.escribir_portapapeles(texto_antes)
        resultado["ok"] = True
    except AssertionError as e:
        try:
            diag = js("JSON.stringify({trab: st.trabajando, vers: st.versiones.length, estado: estado.textContent})")
        except Exception:  # noqa: BLE001
            diag = "?"
        resultado["detalle"] = f"{e} | popup visible={a.popup.visible()} {diag} pedidos={len(a.motor.pedidos)}"
    except Exception as e:  # noqa: BLE001
        resultado["detalle"] = f"{type(e).__name__}: {e}"
    finally:
        a.en_ui(a.salir)


obj = subprocess.Popen([sys.executable, str(RAIZ / "herramientas" / "objetivo.py"), str(salida)])
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    a = app_mod.App(dict(app_mod.DEFAULTS))
    a._iniciar_bandeja = lambda: None
    a.correr(al_arrancar=lambda: threading.Thread(target=piloto, args=(a,), daemon=True).start())
finally:
    obj.kill()
print("OK" if resultado["ok"] else f"FALLO: {resultado['detalle']}")
print("captura:", captura)
