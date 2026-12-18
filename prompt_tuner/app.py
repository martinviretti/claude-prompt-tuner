"""Une todo: atajo -> copia la caja -> Claude mejora -> popup -> pega."""
from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from pathlib import Path

import webview

from . import contexto, formato, ventanas
from .motor import ErrorMotor, Motor
from .popup_web import PopupWeb

DATOS = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "PromptTuner"
CONFIG = DATOS / "config.json"
# Antes la app se llamaba Afinador: si quedó su config, se reusa.
CONFIG_VIEJA = DATOS.parent / "Afinador" / "config.json"
DEFAULTS = {
    "modelo": "claude-sonnet-5-5",
    "esfuerzo": "low",
    "usar_contexto_de_sesion": True,
}

log = logging.getLogger("prompt_tuner")


def cargar_config() -> dict:
    DATOS.mkdir(parents=True, exist_ok=True)
    cfg = dict(DEFAULTS)
    if not CONFIG.exists() and CONFIG_VIEJA.exists():
        CONFIG.write_bytes(CONFIG_VIEJA.read_bytes())
    if CONFIG.exists():
        try:
            cfg.update(json.loads(CONFIG.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            log.warning("config.json inválido, uso valores por defecto")
    else:
        CONFIG.write_text(json.dumps(DEFAULTS, indent=2, ensure_ascii=False), encoding="utf-8")
    return cfg


class App:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.cola: queue.Queue = queue.Queue()
        self.motor = Motor(cfg["modelo"], cfg["esfuerzo"])
        self.popup = PopupWeb(
            self._pegar, self._cerrado, self._responder, self._remejorar,
            al_mover=self._guardar_posicion, pos_relativa=cfg.get("posicion_relativa"),
            al_elegir_sesion=self._elegir_sesion,
        )
        self.objetivo: ventanas.Ventana | None = None
        self.portapapeles_anterior: str | None = None
        self.original = ""
        self.respuestas: list[tuple[str, str]] = []
        self.trabajo = 0  # id del pedido vigente: los viejos se ignoran
        self.ocupado = threading.Event()
        self.atajo = ventanas.Atajo(self._disparo)
        self.bandeja = None

    # --- ciclo -------------------------------------------------------------------
    def correr(self, al_arrancar=None):
        """Bloquea: la ventana web necesita el hilo principal."""
        def _arranque():
            self.motor.precalentar()
            self.atajo.start()
            self._iniciar_bandeja()
            threading.Thread(target=self._procesar_cola, daemon=True, name="ui").start()
            log.info("prompt tuner listo")
            if al_arrancar:
                al_arrancar()
        webview.start(_arranque, gui="edgechromium", private_mode=True)

    def _procesar_cola(self):
        # Un solo hilo ejecuta las acciones de interfaz, en orden.
        while True:
            fn, args = self.cola.get()
            if fn is None:
                return
            try:
                fn(*args)
            except Exception:  # noqa: BLE001
                log.exception("error en la interfaz")

    def en_ui(self, fn, *args):
        self.cola.put((fn, args))

    # --- atajo (hilo del atajo) ---------------------------------------------------
    def _disparo(self, v: ventanas.Ventana):
        if self.ocupado.is_set():
            return
        self.ocupado.set()
        try:
            texto, anterior = ventanas.copiar_caja(v.hwnd)
        except Exception:  # noqa: BLE001
            log.exception("no pude copiar la caja")
            texto, anterior = "", None
        if len(texto) > 20000:
            texto = texto[:20000]
        self.en_ui(self._abrir, v, texto, anterior)

    # --- interfaz -----------------------------------------------------------------
    def _abrir(self, v: ventanas.Ventana, texto: str, anterior: str | None):
        self.objetivo = v
        self.portapapeles_anterior = anterior
        self.original = texto
        self.respuestas = []
        self._ctx = None  # se lee una vez por popup y se reusa en los ajustes
        self._eleccion: contexto.Eleccion | None = None
        self.popup.mostrar(texto, ventanas.rect_de(v.hwnd), ventanas.area_trabajo(v.hwnd))
        if texto.strip():
            self._lanzar(texto)

    def _contexto(self) -> str:
        v = self.objetivo
        if self._ctx is None:
            usar = self.cfg.get("usar_contexto_de_sesion", True) and v is not None and v.tipo == "escritorio"
            if not usar:
                self._ctx = ""
                return ""
            t0 = time.monotonic()
            try:
                el = contexto.candidatas(v.titulo)
            except Exception:  # noqa: BLE001
                log.exception("no pude ver las sesiones abiertas")
                el = contexto.Eleccion([], None)
            self._eleccion = el
            self._ctx = contexto.texto_de(el.elegida)
            log.info("contexto: %.2f s, %d candidatas%s", time.monotonic() - t0, len(el.lista),
                     ", ambigua" if el.ambigua else "")
            if len(el.lista) > 1 or el.ambigua:
                self.en_ui(self._mostrar_sesiones, el)
        return self._ctx

    def _mostrar_sesiones(self, el: contexto.Eleccion):
        if self._eleccion is not el or not self.popup.visible():
            return
        lista = [{"id": c.id, "titulo": c.titulo or "Sin título",
                  "carpeta": Path(c.carpeta).name if c.carpeta else ""} for c in el.lista]
        self.popup.sesiones(lista, el.elegida.id if el.elegida else "", el.ambigua)

    def _elegir_sesion(self, sesion_id: str):
        """Elegiste en el popup de qué conversación tomar el contexto: se rehace con esa."""
        el = self._eleccion
        if el is None:
            return
        contexto.recordar(el, sesion_id)
        elegida = next((c for c in el.lista if c.id == sesion_id), None)
        misma = elegida is el.elegida
        el.elegida, el.ambigua = elegida, False
        if misma:
            return  # confirmaste la que ya estaba usando
        self._ctx = contexto.texto_de(elegida) if elegida else ""
        log.info("contexto: sesión elegida a mano")
        if self.original.strip():
            self.respuestas = []
            self._lanzar(self.original)

    def _lanzar(self, borrador: str, modo: str = "mejorar", base: str = ""):
        self.trabajo += 1
        mi_id = self.trabajo
        v = self.objetivo
        destino = "chat" if v is not None and v.tipo == "web" else "escritorio"
        respuestas = list(self.respuestas)

        def _hilo():
            t0 = time.monotonic()
            ctx = self._contexto()
            ultimo = [0.0]
            avisado = [False]

            def _avance(crudo: str):
                if not avisado[0]:
                    listo = formato.prompt_completo(crudo)
                    if listo:
                        # Ya se puede pegar: el resto (alternativa, preguntas) sigue llegando.
                        avisado[0] = True
                        self.en_ui(self._si_vigente, mi_id, self.popup.prompt_listo,
                                   listo, formato.entendi_parcial(crudo))
                        return
                ahora = time.monotonic()
                if ahora - ultimo[0] > 0.06:  # no saturar la interfaz
                    ultimo[0] = ahora
                    self.en_ui(self._si_vigente, mi_id, self.popup.avance,
                               formato.prompt_parcial(crudo), formato.entendi_parcial(crudo))

            try:
                crudo = self.motor.mejorar(
                    borrador, ctx, respuestas, al_avanzar=_avance,
                    cancelado=lambda: mi_id != self.trabajo,
                    destino=destino, modo=modo, base=base,
                )
                r = formato.parsear(crudo)
                self.en_ui(self._si_vigente, mi_id, self.popup.resultado, r, time.monotonic() - t0)
            except ErrorMotor as e:
                log.error("motor: %s", e)
                self.en_ui(self._si_vigente, mi_id, self.popup.error, _explicar(str(e)))
            except Exception as e:  # noqa: BLE001
                log.exception("fallo inesperado")
                self.en_ui(self._si_vigente, mi_id, self.popup.error, f"Error: {e}")

        threading.Thread(target=_hilo, daemon=True).start()

    def _si_vigente(self, mi_id, fn, *args):
        if mi_id == self.trabajo and self.popup.visible():
            fn(*args)

    def _responder(self, respuestas: list[tuple[str, str]], base: str):
        """Contestaste preguntas: se ajusta la versión que estás viendo, no se rehace."""
        previas = {p: r for p, r in self.respuestas}
        previas.update(dict(respuestas))
        self.respuestas = list(previas.items())
        self._lanzar(self.original, modo="ajustar", base=base)

    def _remejorar(self, texto: str, primera: bool):
        """Ctrl+Space dentro del popup: primera pasada si la caja estaba vacía, si no, pulir."""
        if primera or not self.original.strip():
            self.original = texto
            self.respuestas = []
            self._lanzar(texto)
        else:
            self._lanzar(texto, modo="pulir")

    def _pegar(self, texto: str, enviar: bool):
        v = self.objetivo
        self.trabajo += 1
        self.popup.ocultar()
        self.ocupado.clear()
        if v is None:
            return
        threading.Thread(
            target=ventanas.pegar_en, args=(v.hwnd, texto, enviar, self.portapapeles_anterior), daemon=True
        ).start()

    def _guardar_posicion(self, pos: tuple[int, int]):
        """Recuerda dónde dejaste el popup, relativo a la ventana de Claude."""
        self.cfg["posicion_relativa"] = list(pos)
        try:
            actual = json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}
            actual["posicion_relativa"] = list(pos)
            CONFIG.write_text(json.dumps(actual, indent=2, ensure_ascii=False), encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            log.warning("no pude guardar la posición")

    def _cerrado(self, volver: bool):
        self.trabajo += 1
        self.ocupado.clear()
        v = self.objetivo
        if v is not None and volver:
            threading.Thread(target=ventanas.traer_al_frente, args=(v.hwnd,), daemon=True).start()
        # Restauramos lo que tenías en el portapapeles antes de apretar el atajo.
        ant = self.portapapeles_anterior
        threading.Thread(target=ventanas.escribir_portapapeles, args=(ant,), daemon=True).start()

    # --- bandeja ------------------------------------------------------------------
    def _iniciar_bandeja(self):
        try:
            import pystray
            from .icono import imagen_icono
        except Exception:  # noqa: BLE001
            log.exception("sin icono de bandeja")
            return

        def _pausar(icon, item):
            self.atajo.pausado = not self.atajo.pausado

        def _log(icon, item):
            os.startfile(DATOS / "prompt-tuner.log")  # noqa: S606

        def _config(icon, item):
            os.startfile(CONFIG)  # noqa: S606

        def _salir(icon, item):
            icon.stop()
            self.en_ui(self.salir)

        menu = pystray.Menu(
            pystray.MenuItem("Prompt Tuner · Ctrl+Space en Claude", None, enabled=False),
            pystray.MenuItem("Pausar atajo", _pausar, checked=lambda i: self.atajo.pausado),
            pystray.MenuItem("Configuración", _config),
            pystray.MenuItem("Ver registro", _log),
            pystray.MenuItem("Salir", _salir),
        )
        self.bandeja = pystray.Icon("prompt_tuner", imagen_icono(), "Prompt Tuner", menu)
        self.bandeja.run_detached()

    def salir(self):
        self.atajo.parar()
        self.motor.cerrar()
        if self.bandeja:
            try:
                self.bandeja.stop()
            except Exception:  # noqa: BLE001
                pass
        self.cola.put((None, ()))
        for w in list(webview.windows):
            w.destroy()


def _explicar(err: str) -> str:
    e = err.lower()
    if "managed settings" in e or "auth" in e or "login" in e:
        return "Claude Code no tiene sesión válida: corré `claude auth login` en una terminal."
    if "model" in e and ("not" in e or "invalid" in e):
        return "Tu cuenta no tiene ese modelo: cambialo en Configuración."
    return f"Claude Code falló: {err[:90]}"
