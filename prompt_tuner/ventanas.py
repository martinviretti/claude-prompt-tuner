"""Todo lo de Windows: qué ventana está adelante, el atajo, teclas y portapapeles.

El atajo se registra con RegisterHotKey (la API normal de Windows para atajos
globales) SOLO mientras una ventana de Claude está adelante. No hay ganchos de
teclado de bajo nivel: Prompt Tuner no ve ninguna otra tecla que escribas.
"""
from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable

import win32clipboard
import win32con

log = logging.getLogger("prompt_tuner.ventanas")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
VK = {"space": 0x20, "a": 0x41, "c": 0x43, "v": 0x56, "enter": 0x0D, "ctrl": 0x11,
      "shift": 0x10, "alt": 0x12}
WM_HOTKEY = 0x0312
PM_REMOVE = 0x0001
KEYEVENTF_KEYUP = 0x0002
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

NAVEGADORES = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "arc.exe"}
APP_CLAUDE = {"claude.exe"}

user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                wintypes.UINT, wintypes.UINT]
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]


@dataclass
class Ventana:
    hwnd: int
    titulo: str
    exe: str

    @property
    def tipo(self) -> str | None:
        """'escritorio' (app de Claude), 'web' (claude.ai en navegador) o None."""
        prueba = os.environ.get("PROMPT_TUNER_PRUEBA_TITULO")
        if prueba and prueba in self.titulo:
            return "escritorio"
        if self.exe in APP_CLAUDE and self.titulo:
            return "escritorio"
        if self.exe in NAVEGADORES and "claude" in self.titulo.lower():
            return "web"
        return None


def _exe_de(hwnd: int) -> str:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return os.path.basename(buf.value).lower()
        return ""
    finally:
        kernel32.CloseHandle(h)


def ventana_activa() -> Ventana | None:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return Ventana(int(hwnd), buf.value, _exe_de(hwnd))


def rect_de(hwnd: int) -> tuple[int, int, int, int] | None:
    r = wintypes.RECT()
    if user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return r.left, r.top, r.right, r.bottom
    return None


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]


user32.MonitorFromPoint.restype = wintypes.HMONITOR
user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]


def area_de_punto(x: int, y: int) -> tuple[int, int, int, int] | None:
    return _area_de_monitor(user32.MonitorFromPoint(wintypes.POINT(x, y), 2))


def area_trabajo(hwnd: int) -> tuple[int, int, int, int] | None:
    """Área útil (sin barra de tareas) del monitor donde está esa ventana."""
    return _area_de_monitor(user32.MonitorFromWindow(hwnd, 2))  # MONITOR_DEFAULTTONEAREST


def _area_de_monitor(mon) -> tuple[int, int, int, int] | None:
    if not mon:
        return None
    mi = _MONITORINFO()
    mi.cbSize = ctypes.sizeof(_MONITORINFO)
    if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return None
    w = mi.rcWork
    return w.left, w.top, w.right, w.bottom


# --- atajo ----------------------------------------------------------------------
class Atajo(threading.Thread):
    """Registra Ctrl+Space solo mientras Claude está adelante."""

    ID = 0xAF1

    def __init__(self, al_disparar: Callable[[Ventana], None], mods=MOD_CONTROL, tecla=VK["space"]):
        super().__init__(daemon=True, name="atajo")
        self.al_disparar = al_disparar
        self.mods = mods | MOD_NOREPEAT
        self.tecla = tecla
        self.pausado = False
        self._parar = threading.Event()
        self._registrado = False
        self._ultima: Ventana | None = None

    def parar(self):
        self._parar.set()

    def run(self):
        msg = wintypes.MSG()
        while not self._parar.is_set():
            v = ventana_activa()
            quiere = bool(v and v.tipo) and not self.pausado
            if quiere and not self._registrado:
                if user32.RegisterHotKey(None, self.ID, self.mods, self.tecla):
                    self._registrado = True
                else:
                    log.warning("no pude registrar el atajo (¿otro programa lo usa?): %s",
                                ctypes.get_last_error())
            elif not quiere and self._registrado:
                user32.UnregisterHotKey(None, self.ID)
                self._registrado = False
            if v and v.tipo:
                self._ultima = v
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                if msg.message == WM_HOTKEY and msg.wParam == self.ID:
                    objetivo = ventana_activa()
                    if objetivo and objetivo.tipo:
                        try:
                            self.al_disparar(objetivo)
                        except Exception:  # noqa: BLE001
                            log.exception("error al disparar")
            time.sleep(0.05)
        if self._registrado:
            user32.UnregisterHotKey(None, self.ID)


# --- teclas -----------------------------------------------------------------------
def _tecla(vk: int, soltar: bool = False):
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP if soltar else 0, 0)


def combinacion(*teclas: str):
    vks = [VK[t] for t in teclas]
    for vk in vks:
        _tecla(vk)
        time.sleep(0.01)
    for vk in reversed(vks):
        _tecla(vk, soltar=True)
        time.sleep(0.01)


def esperar_teclas_sueltas(timeout: float = 0.8):
    """Espera a que sueltes Ctrl/Space/Shift/Alt antes de mandar teclas nuestras."""
    fin = time.monotonic() + timeout
    while time.monotonic() < fin:
        apretadas = any(user32.GetAsyncKeyState(VK[t]) & 0x8000 for t in ("ctrl", "space", "shift", "alt"))
        if not apretadas:
            return
        time.sleep(0.02)


def traer_al_frente(hwnd: int) -> bool:
    if not user32.IsWindow(hwnd):
        return False
    # Truco conocido: un Alt suelto destraba SetForegroundWindow si Windows lo bloquea.
    ok = user32.SetForegroundWindow(hwnd)
    if not ok:
        _tecla(VK["alt"])
        _tecla(VK["alt"], soltar=True)
        ok = user32.SetForegroundWindow(hwnd)
    time.sleep(0.08)
    return bool(ok)


# --- portapapeles --------------------------------------------------------------
def _abrir_portapapeles(intentos: int = 20) -> bool:
    for _ in range(intentos):
        try:
            win32clipboard.OpenClipboard()
            return True
        except Exception:  # noqa: BLE001  (otro programa lo tiene abierto)
            time.sleep(0.02)
    return False


def leer_portapapeles() -> str | None:
    if not _abrir_portapapeles():
        return None
    try:
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
        return None
    finally:
        win32clipboard.CloseClipboard()


def escribir_portapapeles(texto: str | None):
    if not _abrir_portapapeles():
        return
    try:
        win32clipboard.EmptyClipboard()
        if texto is not None:
            win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, texto)
    finally:
        win32clipboard.CloseClipboard()


def secuencia_portapapeles() -> int:
    return user32.GetClipboardSequenceNumber()


def copiar_caja(hwnd: int) -> tuple[str, str | None]:
    """Selecciona todo en la caja enfocada y lo copia.

    Devuelve (texto_de_la_caja, portapapeles_anterior) para poder restaurarlo.
    """
    anterior = leer_portapapeles()
    esperar_teclas_sueltas()
    if not es_la_de_adelante(hwnd):
        return "", anterior
    sec = secuencia_portapapeles()
    combinacion("ctrl", "a")
    time.sleep(0.04)
    combinacion("ctrl", "c")
    fin = time.monotonic() + 0.6
    while time.monotonic() < fin and secuencia_portapapeles() == sec:
        time.sleep(0.02)
    if secuencia_portapapeles() == sec:
        return "", anterior  # no se copió nada: la caja estaba vacía
    texto = leer_portapapeles() or ""
    return texto, anterior


def es_la_de_adelante(hwnd: int) -> bool:
    return int(user32.GetForegroundWindow() or 0) == int(hwnd)


def pegar_en(hwnd: int, texto: str, enviar: bool, anterior: str | None) -> bool:
    """Pega `texto` en la caja de Claude. Si no logra traer Claude al frente, no manda
    ninguna tecla (nunca pega en otra ventana) y deja el texto en el portapapeles."""
    escribir_portapapeles(texto)
    traer_al_frente(hwnd)
    esperar_teclas_sueltas()
    if not es_la_de_adelante(hwnd):
        log.warning("Claude no quedó al frente: dejo el texto en el portapapeles")
        return False
    combinacion("ctrl", "a")
    time.sleep(0.03)
    combinacion("ctrl", "v")
    if enviar:
        time.sleep(0.15)
        combinacion("enter")

    def _restaurar():
        time.sleep(0.6)
        escribir_portapapeles(anterior)
    threading.Thread(target=_restaurar, daemon=True).start()
    return True


# --- una sola instancia -----------------------------------------------------------
_mutex = None


def instancia_unica(nombre: str = "Local\\PromptTuner") -> bool:
    global _mutex
    _mutex = kernel32.CreateMutexW(None, False, nombre)
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
