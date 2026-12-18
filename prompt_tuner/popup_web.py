"""Popup en una ventana web (WebView2, el motor de Edge) con estética tipo Claude.

La ventana se crea una sola vez, oculta, y se muestra/oculta en cada uso para que
aparezca al instante. El HTML está en ui/popup.html.
"""
from __future__ import annotations

import ctypes
import json
import logging
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Callable

import webview

from . import ventanas
from .formato import Resultado

log = logging.getLogger("prompt_tuner.popup")
HTML = Path(__file__).resolve().parent / "ui" / "popup.html"
ANCHO = 620  # en píxeles lógicos (a escala 100 %)

dwmapi = ctypes.WinDLL("dwmapi")


class _Api:
    """Lo que el JavaScript del popup puede llamar (window.pywebview.api.*)."""

    def __init__(self, popup: "PopupWeb"):
        self._p = popup

    def listo(self):
        self._p._listo.set()

    def altura(self, h):
        self._p._nuevo_alto(int(h))

    def pegar(self, texto, enviar):
        self._p.ocultar()
        self._p.al_pegar(texto, bool(enviar))

    def cerrar(self, volver=True):
        self._p.cerrar(volver=bool(volver))

    def perdioFoco(self):  # noqa: N802 (nombre que usa el JS)
        if self._p.visible() and not self._p._arrastrando():
            self._p.cerrar(volver=False)

    def responder(self, respuestas, base):
        pares = [(str(p), str(r)) for p, r in respuestas]
        self._p.al_responder(pares, str(base))

    def remejorar(self, texto, primera=False):
        self._p.al_remejorar(str(texto), bool(primera))

    def elegirSesion(self, sesion_id):  # noqa: N802
        self._p.al_elegir_sesion(str(sesion_id or ""))


class PopupWeb:
    def __init__(
        self,
        al_pegar: Callable[[str, bool], None],
        al_cerrar: Callable[[bool], None],
        al_responder: Callable[[list[tuple[str, str]], str], None],
        al_remejorar: Callable[[str, bool], None],
        al_mover: Callable[[tuple[int, int]], None] = lambda pos: None,
        pos_relativa: tuple[int, int] | None = None,
        al_elegir_sesion: Callable[[str], None] = lambda sesion_id: None,
    ):
        self.al_pegar = al_pegar
        self.al_cerrar = al_cerrar
        self.al_responder = al_responder
        self.al_remejorar = al_remejorar
        self.al_mover = al_mover
        self.al_elegir_sesion = al_elegir_sesion
        self.pos_relativa = tuple(pos_relativa) if pos_relativa else None
        self._listo = threading.Event()
        self._visible = False
        self._alto = 220
        self._rect = None
        self._area = None
        self._ancla = None  # (x, borde_inferior) en píxeles físicos
        self._hwnd = 0
        self._ultima_pos = None
        self.win = webview.create_window(
            "Prompt Tuner", url=str(HTML), js_api=_Api(self), width=ANCHO, height=self._alto,
            frameless=True, on_top=True, hidden=True, resizable=False, focus=True,
            background_color="#faf9f5", easy_drag=False, shadow=True,
        )
        self.win.events.shown += self._al_mostrarse
        self.win.events.moved += self._al_moverse

    # --- utilidades de ventana ---------------------------------------------------
    def _escala(self) -> float:
        if not self._hwnd:
            return 1.0
        try:
            return ctypes.windll.user32.GetDpiForWindow(self._hwnd) / 96.0
        except Exception:  # noqa: BLE001
            return 1.0

    def _al_mostrarse(self):
        try:
            self._hwnd = int(self.win.native.Handle.ToInt64())
            # Esquinas redondeadas de Windows 11 (DWMWA_WINDOW_CORNER_PREFERENCE = 33, ROUND = 2).
            pref = ctypes.c_int(2)
            dwmapi.DwmSetWindowAttribute(self._hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        except Exception:  # noqa: BLE001
            log.exception("no pude ajustar la ventana")

    def _arrastrando(self) -> bool:
        return bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)

    def _al_moverse(self, x, y):
        # pywebview avisa cada movimiento; guardamos la posición cuando la movés vos.
        if not self._visible or not self._arrastrando():
            return
        self._ultima_pos = (x, y)
        threading.Timer(0.35, self._fin_arrastre, args=((x, y),)).start()

    def _fin_arrastre(self, pos):
        if self._arrastrando() or pos != self._ultima_pos:
            return
        r = ventanas.rect_de(self._hwnd) if self._hwnd else None
        if not r:
            return
        x, y, _, abajo = r
        self._ancla = (x, abajo)
        self._area = ventanas.area_de_punto((r[0] + r[2]) // 2, (r[1] + r[3]) // 2) or self._area
        if self._rect:
            l, t, rr, b = self._rect
            self.pos_relativa = (x - l, b - abajo)
            self.al_mover(self.pos_relativa)

    def _js(self, codigo: str):
        if self._listo.wait(5):
            self.win.evaluate_js(codigo)

    def _llamar(self, metodo: str, *args):
        self._js(f"window.promptTuner.{metodo}({', '.join(json.dumps(a, ensure_ascii=False) for a in args)})")

    # --- ubicación (en píxeles físicos, como Windows) ----------------------------
    def _colocar(self):
        if not self._ancla:
            return
        esc = self._escala()
        ancho = int(ANCHO * esc)
        alto = int(self._alto * esc)
        al, at, ar, ab = self._area or (0, 0, 1920, 1080)
        x, abajo = self._ancla
        x = max(al + 8, min(x, ar - ancho - 8))
        y = max(at + 8, min(abajo - alto, ab - alto - 8))
        # Movemos y redimensionamos con Win32 para no depender de la escala que use pywebview.
        if self._hwnd:
            ctypes.windll.user32.SetWindowPos(self._hwnd, 0, x, y, ancho, alto, 0x0014)  # NOZORDER|NOACTIVATE
        else:
            self.win.move(x, y)

    def _nuevo_alto(self, h: int):
        h = max(120, min(h, 760))
        if h == self._alto:
            return
        self._alto = h
        self._colocar()

    # --- interfaz que usa la app -----------------------------------------------------
    def mostrar(self, original: str, rect, area):
        self._rect, self._area = rect, area
        esc_guess = 1.0
        if rect:
            l, t, r, b = rect
            if self.pos_relativa:
                dx, dabajo = self.pos_relativa
                self._ancla = (l + dx, b - dabajo)
            else:
                ancho = int(ANCHO * (self._escala() or esc_guess))
                self._ancla = (l + (r - l - ancho) // 2, b - 150)
        elif area:
            al, at, ar, ab = area
            self._ancla = (al + (ar - al) // 2 - ANCHO // 2, at + (ab - at) * 2 // 3)
        self._llamar("mostrar", original)
        self._visible = True
        self.win.show()
        self._colocar()
        if self._hwnd:
            ventanas.traer_al_frente(self._hwnd)

    def avance(self, parcial: str, entendi: str = ""):
        self._llamar("avance", parcial, entendi)

    def prompt_listo(self, prompt: str, entendi: str = ""):
        self._llamar("promptListo", prompt, entendi)

    def sesiones(self, lista: list[dict], elegida: str, ambigua: bool):
        self._llamar("sesiones", lista, elegida, ambigua)

    def trabajando(self, msg: str = "Afinando…"):
        self._llamar("trabajando", msg)

    def resultado(self, r: Resultado, segundos: float):
        d = asdict(r)
        d["segundos"] = segundos
        self._llamar("resultado", d)

    def error(self, mensaje: str):
        self._llamar("error", mensaje[:140])

    def visible(self) -> bool:
        return self._visible

    def ocultar(self):
        self._visible = False
        self.win.hide()

    def cerrar(self, volver: bool = True):
        if self._visible:
            self.ocultar()
            self.al_cerrar(volver)
