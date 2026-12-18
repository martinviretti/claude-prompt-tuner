"""Motor: le pide a Claude que mejore el prompt usando la sesión logueada de Claude Code.

No usa API key: lanza el CLI de Claude Code (`claude -p`), que se autentica con tu
cuenta de Claude. Para que sea rápido, deja siempre UN proceso
"precalentado" esperando: el arranque del CLI (unos segundos) ya está pagado cuando
apretás el atajo. Cada proceso atiende un solo pedido y se descarta.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

from . import formato

log = logging.getLogger("prompt_tuner.motor")

AQUI = Path(__file__).resolve().parent
PROMPT_SISTEMA = AQUI / "prompt_sistema.md"
CREATE_NO_WINDOW = 0x08000000
MAX_EDAD_PROCESO = 20 * 60  # segundos: el precalentado se renueva de fondo cada 20 min
GRACIA = 5 * 60             # al pedir, se acepta uno un poco más viejo antes que arrancar en frío
CADA_CUANTO = 30            # segundos entre chequeos del precalentado


class ErrorMotor(Exception):
    pass


def _version(p: Path) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in p.name.split("."))
    except ValueError:
        return (0,)


def encontrar_claude() -> str:
    """Busca el ejecutable de Claude Code.

    Prioridad: variable PROMPT_TUNER_CLAUDE, el CLI que trae la app de escritorio (se
    actualiza sola), y por último `claude` del PATH.
    """
    forzado = os.environ.get("PROMPT_TUNER_CLAUDE")
    if forzado and Path(forzado).exists():
        return forzado
    base = Path(os.environ.get("APPDATA", "")) / "Claude" / "claude-code"
    if base.is_dir():
        versiones = sorted((d for d in base.iterdir() if d.is_dir()), key=_version, reverse=True)
        for v in versiones:
            for exe in v.glob("*/claude.exe"):
                return str(exe)
    en_path = shutil.which("claude")
    if en_path:
        return en_path
    raise ErrorMotor("No encontré Claude Code. Instalá el CLI o la app de escritorio.")


def _entorno_limpio() -> dict[str, str]:
    """Entorno sin variables de una sesión de Claude Code ni API keys.

    Así el CLI usa la cuenta logueada (no una API key suelta) y no se confunde si
    Prompt Tuner se lanzó desde adentro de una sesión.
    """
    env = {}
    for k, v in os.environ.items():
        ku = k.upper()
        if ku.startswith(("CLAUDE_CODE_", "CLAUDE_AGENT_SDK")) or ku in {
            "CLAUDECODE", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
            "CLAUDE_PID", "CLAUDE_EFFORT",
        }:
            continue
        env[k] = v
    return env


class _Proceso:
    def __init__(self, exe: str, modelo: str, esfuerzo: str):
        cmd = [
            exe, "-p",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--include-partial-messages",
            "--verbose",
            "--model", modelo,
            "--effort", esfuerzo,
            "--tools", "",
            "--strict-mcp-config",
            "--no-session-persistence",
            # Sin settings ni CLAUDE.md del usuario: el Claude de destino ya los conoce,
            # y si Prompt Tuner los ve, los repite dentro del prompt.
            "--setting-sources", "",
            "--settings", json.dumps({"disableAllHooks": True}),
            "--system-prompt-file", str(PROMPT_SISTEMA),
        ]
        self.creado = time.monotonic()
        self.p = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(AQUI),
            env=_entorno_limpio(),
            creationflags=CREATE_NO_WINDOW,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self._stderr: list[str] = []
        threading.Thread(target=self._leer_stderr, daemon=True).start()

    def _leer_stderr(self):
        for linea in self.p.stderr:
            self._stderr.append(linea)
            if len(self._stderr) > 50:
                self._stderr.pop(0)

    def vivo(self) -> bool:
        return self.p.poll() is None

    def edad(self) -> float:
        return time.monotonic() - self.creado

    def viejo(self, limite: float | None = None) -> bool:
        return self.edad() > (MAX_EDAD_PROCESO if limite is None else limite)

    def matar(self):
        try:
            self.p.kill()
        except Exception:
            pass

    def error(self) -> str:
        return "".join(self._stderr).strip()[-600:]


class Motor:
    def __init__(self, modelo: str = "claude-sonnet-5-5", esfuerzo: str = "low"):
        self.modelo = modelo
        self.esfuerzo = esfuerzo
        self.exe = encontrar_claude()
        self._listo: _Proceso | None = None
        self._lock = threading.Lock()
        self._vigilando = False
        log.info("motor: exe=%s modelo=%s esfuerzo=%s", self.exe, modelo, esfuerzo)

    # --- proceso precalentado -------------------------------------------------
    def _renovar(self):
        """Deja listo un proceso nuevo si no hay uno sano. El arranque va fuera del lock."""
        with self._lock:
            if self._listo and self._listo.vivo() and not self._listo.viejo():
                return
        try:
            nuevo = _Proceso(self.exe, self.modelo, self.esfuerzo)
        except Exception as e:  # noqa: BLE001
            log.error("no pude lanzar claude: %s", e)
            return
        with self._lock:
            viejo, self._listo = self._listo, nuevo
        if viejo:
            viejo.matar()

    def precalentar(self):
        threading.Thread(target=self._renovar, daemon=True).start()
        if not self._vigilando:
            # Sin esto, después de un rato sin usarlo el precalentado ya estaba vencido
            # y el pedido pagaba el arranque en frío del CLI.
            self._vigilando = True
            threading.Thread(target=self._vigilar, daemon=True, name="precalentado").start()

    def _vigilar(self):
        while self._vigilando:
            time.sleep(CADA_CUANTO)
            if self._vigilando:
                self._renovar()

    def _tomar(self) -> tuple[_Proceso, str]:
        with self._lock:
            p = self._listo
            self._listo = None
        if p is None or not p.vivo() or p.viejo(MAX_EDAD_PROCESO + GRACIA):
            if p:
                p.matar()
            return _Proceso(self.exe, self.modelo, self.esfuerzo), "frío"
        return p, f"precalentado {p.edad() / 60:.0f} min"

    def cerrar(self):
        self._vigilando = False
        with self._lock:
            if self._listo:
                self._listo.matar()
                self._listo = None

    # --- pedido ---------------------------------------------------------------
    def mejorar(
        self,
        borrador: str,
        contexto: str = "",
        respuestas: list[tuple[str, str]] | None = None,
        al_avanzar: Callable[[str], None] | None = None,
        cancelado: Callable[[], bool] | None = None,
        destino: str = "escritorio",
        modo: str = "mejorar",
        base: str = "",
    ) -> str:
        """Devuelve la respuesta cruda del modelo. Llama a `al_avanzar(texto_acumulado)`."""
        mensaje = armar_mensaje(borrador, contexto, respuestas, destino, modo, base)
        t0 = time.monotonic()
        proc, como = self._tomar()
        self.precalentar()  # el próximo ya va arrancando
        linea_in = json.dumps(
            {"type": "user", "message": {"role": "user", "content": mensaje}},
            ensure_ascii=False,
        )
        try:
            proc.p.stdin.write(linea_in + "\n")
            proc.p.stdin.close()
        except OSError as e:
            proc.matar()
            raise ErrorMotor(f"Claude Code se cerró antes de tiempo. {proc.error()}") from e

        acumulado = ""
        final = None
        t_primero = t_prompt = None
        try:
            for linea in proc.p.stdout:
                if cancelado and cancelado():
                    proc.matar()
                    return acumulado
                linea = linea.strip()
                if not linea:
                    continue
                try:
                    ev = json.loads(linea)
                except json.JSONDecodeError:
                    continue
                tipo = ev.get("type")
                if tipo == "stream_event":
                    e = ev.get("event", {})
                    if e.get("type") == "content_block_delta":
                        d = e.get("delta", {})
                        if d.get("type") == "text_delta":
                            acumulado += d.get("text", "")
                            if t_primero is None:
                                t_primero = time.monotonic() - t0
                            if t_prompt is None and formato.prompt_completo(acumulado) is not None:
                                t_prompt = time.monotonic() - t0
                            if al_avanzar:
                                al_avanzar(acumulado)
                elif tipo == "result":
                    if ev.get("is_error"):
                        raise ErrorMotor(str(ev.get("result") or ev.get("subtype") or "error"))
                    final = ev.get("result")
                    break
        finally:
            proc.matar()
        # Solo tamaños y tiempos: nunca el texto (DLP).
        log.info("pedido %s: %d caracteres de borrador, %d de contexto, %s; primer texto %s s, "
                 "versión lista %s s, total %.1f s", modo, len(borrador), len(contexto), como,
                 _seg(t_primero), _seg(t_prompt), time.monotonic() - t0)
        if final is None and not acumulado:
            raise ErrorMotor(proc.error() or "Claude Code no devolvió nada.")
        return final if isinstance(final, str) and final.strip() else acumulado


def _seg(t: float | None) -> str:
    return "-" if t is None else f"{t:.1f}"


DESTINOS = {
    "codigo": "Claude Code (agente que trabaja en el proyecto: lee archivos, edita y corre comandos)",
    "chat": "chat de claude.ai (conversación, sin acceso a archivos)",
    "escritorio": "la app de escritorio de Claude: puede ser Claude Code o un chat; deducilo del borrador y del contexto",
}


def armar_mensaje(
    borrador: str,
    contexto: str = "",
    respuestas: list[tuple[str, str]] | None = None,
    destino: str = "escritorio",
    modo: str = "mejorar",
    base: str = "",
) -> str:
    """Arma el pedido al modelo.

    modo "mejorar": primera pasada sobre el borrador.
    modo "ajustar": la persona contestó preguntas; se ajusta `base` (la versión actual).
    modo "pulir": la persona editó la versión y pidió otra pasada.
    """
    partes = [f"Destino del prompt: {DESTINOS.get(destino, DESTINOS['escritorio'])}."]
    if contexto.strip():
        partes.append(
            "Contexto de la conversación en curso, para entender a qué se refiere la persona "
            "(no lo copies entero en el prompt):\n<contexto>\n" + contexto.strip() + "\n</contexto>"
        )
    if modo == "ajustar" and base.strip():
        partes.append("Borrador original de la persona:\n<borrador>\n" + borrador.strip() + "\n</borrador>")
        partes.append("Versión actual (ya mejorada):\n<version_actual>\n" + base.strip() + "\n</version_actual>")
        lineas = "\n".join(f"- {p} -> {r}" for p, r in (respuestas or []))
        partes.append(
            "La persona respondió estas preguntas:\n" + lineas + "\n\n"
            "Ajustá la versión actual para incorporar las respuestas, cambiando solo lo necesario. "
            "No vuelvas a hacer esas preguntas; hacé otras solo si las respuestas abren algo nuevo importante."
        )
    elif modo == "pulir":
        partes.append(
            "La persona ya editó este prompt a mano y pide una última pasada. Respetá sus cambios, "
            "corregí lo que haga falta y no lo alargues:\n<borrador>\n" + borrador.strip() + "\n</borrador>"
        )
    else:
        partes.append("Borrador de prompt a mejorar:\n<borrador>\n" + borrador.strip() + "\n</borrador>")
        if respuestas:
            lineas = "\n".join(f"- {p} -> {r}" for p, r in respuestas)
            partes.append("La persona ya respondió estas preguntas (no las repitas):\n" + lineas)
    return "\n\n".join(partes)


def limpiar_texto(t: str) -> str:
    return re.sub(r"\r\n?", "\n", t)
