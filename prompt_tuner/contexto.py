"""Contexto: de qué se viene hablando en la conversación de Claude Code que tenés abierta.

Claude Code guarda cada sesión como un .jsonl en ~/.claude/projects/<carpeta>/.
Cuál es la tuya sale del estado de la app de escritorio (ver `candidatas`): el título
de la ventana si la sesión está en ventana aparte; si no, la enfocada más reciente
en la ventana principal. Si hay empate, el popup te deja elegir y lo recuerda.

Del archivo se extrae: carpeta del proyecto, archivos editados o leídos hace poco,
los últimos mensajes (el último de Claude completo, que suele terminar con la
pregunta o el próximo paso) y nada de resultados de herramientas.
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger("prompt_tuner.contexto")

PROYECTOS = Path.home() / ".claude" / "projects"
MAX_EDAD = 6 * 3600       # sesiones tocadas en las últimas 6 horas
COLA_BYTES = 3_000_000    # leemos solo el final de cada archivo
MAX_MENSAJES = 8
MAX_POR_MENSAJE = 700
MAX_ULTIMO_CLAUDE = 2500
MAX_ARCHIVOS = 10
MAX_TOTAL = 9000
_PREFIJOS_RUIDO = ("<system-reminder", "<command-", "<local-command", "<task-notification",
                   "<pasted_content", "Caveat:", "[Request interrupted")
_HERRAMIENTAS_EDICION = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_HERRAMIENTAS_LECTURA = {"Read"}


@dataclass
class Sesion:
    archivo: Path
    mtime: float
    titulo: str = ""
    carpeta: str = ""
    esperando: bool = False   # el último turno fue de Claude, sin herramientas pendientes
    mensajes: list[tuple[str, str]] = field(default_factory=list)  # (quien, texto)
    editados: list[str] = field(default_factory=list)
    leidos: list[str] = field(default_factory=list)


def _cola(archivo: Path) -> list[str]:
    try:
        tam = archivo.stat().st_size
        with archivo.open("rb") as fh:
            if tam > COLA_BYTES:
                fh.seek(tam - COLA_BYTES)
                fh.readline()  # descartar la línea cortada
            datos = fh.read()
    except OSError:
        return []
    return datos.decode("utf-8", errors="replace").splitlines()


def _texto(contenido) -> str:
    if isinstance(contenido, str):
        return contenido
    if isinstance(contenido, list):
        return "\n".join(b.get("text", "") for b in contenido
                         if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _recortar(t: str, n: int, desde_el_final: bool = False) -> str:
    t = t.strip()
    if len(t) <= n:
        return t
    return ("…" + t[-(n - 1):].lstrip()) if desde_el_final else (t[: n - 1].rstrip() + "…")


def _relativa(ruta: str, carpeta: str) -> str:
    try:
        if carpeta and os.path.normcase(ruta).startswith(os.path.normcase(carpeta)):
            return os.path.relpath(ruta, carpeta).replace("\\", "/")
    except ValueError:
        pass
    return ruta.replace("\\", "/")


def analizar(archivo: Path) -> Sesion:
    s = Sesion(archivo, archivo.stat().st_mtime if archivo.exists() else 0)
    ultimo_rol = None
    ultimo_con_herramientas = False
    for linea in _cola(archivo):
        try:
            ev = json.loads(linea)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        tipo = ev.get("type")
        if tipo == "custom-title" and ev.get("customTitle"):
            s.titulo = str(ev["customTitle"])
            continue
        if tipo not in ("user", "assistant") or ev.get("isSidechain") or ev.get("isMeta"):
            continue
        s.carpeta = ev.get("cwd") or s.carpeta
        contenido = (ev.get("message") or {}).get("content")
        bloques = contenido if isinstance(contenido, list) else []
        usa_herramientas = any(isinstance(b, dict) and b.get("type") in ("tool_use", "tool_result")
                               for b in bloques)
        for b in bloques:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                entrada = b.get("input") or {}
                ruta = entrada.get("file_path") or entrada.get("notebook_path")
                if isinstance(ruta, str):
                    destino = s.editados if b.get("name") in _HERRAMIENTAS_EDICION else (
                        s.leidos if b.get("name") in _HERRAMIENTAS_LECTURA else None)
                    if destino is not None:
                        if ruta in destino:
                            destino.remove(ruta)
                        destino.append(ruta)
        texto = _texto(contenido)
        if texto.strip() and not texto.lstrip().startswith(_PREFIJOS_RUIDO):
            s.mensajes.append(("Persona" if tipo == "user" else "Claude", texto))
            ultimo_rol, ultimo_con_herramientas = tipo, usa_herramientas
        elif usa_herramientas:
            ultimo_rol, ultimo_con_herramientas = tipo, True
    s.esperando = ultimo_rol == "assistant" and not ultimo_con_herramientas
    return s


def sesiones_recientes(raiz: Path = PROYECTOS) -> list[Path]:
    if not raiz.is_dir():
        return []
    ahora = time.time()
    archivos = []
    for carpeta in raiz.iterdir():
        if not carpeta.is_dir():
            continue
        for f in carpeta.glob("*.jsonl"):  # solo primer nivel: deja afuera subagentes
            try:
                t = f.stat().st_mtime
            except OSError:
                continue
            if ahora - t <= MAX_EDAD:
                archivos.append((t, f))
    archivos.sort(reverse=True)
    return [f for _, f in archivos[:8]]


ESTADO_ESCRITORIO = Path(os.environ.get("APPDATA", "")) / "Claude" / "claude-code-sessions"
EMPATE_MS = 2000  # la app marca a la vez todas las sesiones con ventana abierta


@dataclass
class Candidata:
    """Una sesión de la app de escritorio, según su local_*.json."""
    id: str            # local_... (el nombre que usa la app)
    cli: str           # nombre del .jsonl del historial
    titulo: str
    carpeta: str
    foco: float        # lastFocusedAt, en ms
    usuario: float     # latestUserFrameAt: cuándo escribiste ahí por última vez
    archivo: Path | None = None


@dataclass
class Eleccion:
    lista: list[Candidata]          # para el selector del popup, la elegida primero
    elegida: Candidata | None
    ambigua: bool = False           # había varias igual de probables y no sabíamos cuál


_RECORDADAS: dict[frozenset, str] = {}  # grupo de empatadas -> id que elegiste


def _estados(estado: Path) -> list[Candidata]:
    if not estado.is_dir():
        return []
    # scandir: en Windows trae la fecha sin un stat por archivo (hay cientos).
    archivos = []
    for cuenta in estado.iterdir():
        for org in (cuenta.iterdir() if cuenta.is_dir() else ()):
            if not org.is_dir():
                continue
            try:
                with os.scandir(org) as it:
                    archivos += [(e.stat().st_mtime, Path(e.path)) for e in it
                                 if e.name.startswith("local_") and e.name.endswith(".json")]
            except OSError:
                continue
    archivos.sort(reverse=True)
    out = []
    for _, f in archivos[:20]:  # al enfocar, la app reescribe el archivo: las abiertas están arriba
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if d.get("isArchived") or not d.get("cliSessionId"):
            continue
        out.append(Candidata(
            id=str(d.get("sessionId") or f.stem), cli=str(d["cliSessionId"]),
            titulo=str(d.get("title") or ""), carpeta=str(d.get("cwd") or ""),
            foco=float(d.get("lastFocusedAt") or 0), usuario=float(d.get("latestUserFrameAt") or 0),
        ))
    return out


def _en_ventana_aparte(estado: Path) -> set[str]:
    """Sesiones abiertas en su propia ventana (no están en la ventana principal)."""
    try:
        d = json.loads((estado.parent / "session-popouts.json").read_text(encoding="utf-8"))
        return {str(w.get("key")) for w in d.get("windows", []) if w.get("kind") == "session"}
    except (OSError, json.JSONDecodeError, UnicodeDecodeError, AttributeError):
        return set()


def _historial(c: Candidata, raiz: Path) -> Path | None:
    if c.archivo is None:
        c.archivo = next(iter(raiz.glob(f"*/{c.cli}.jsonl")), None)
    return c.archivo


def candidatas(titulo_ventana: str = "", raiz: Path = PROYECTOS,
               estado: Path = ESTADO_ESCRITORIO, maximo: int = 6) -> Eleccion:
    """Qué sesión tenés adelante en la app de escritorio, y cuáles más podrían ser.

    - Una sesión abierta en ventana aparte tiene su título en la ventana: match exacto.
    - La ventana principal se llama "Claude". Al volver a la app, ella marca con el
      mismo `lastFocusedAt` a todas las sesiones con ventana abierta, así que sacamos
      las de ventana aparte y nos quedamos con las empatadas en el foco más reciente.
      Si queda más de una, es ambigua: va la que elegiste la última vez para ese
      mismo grupo o, si no, en la que escribiste más recientemente.
    """
    todas = _estados(estado)
    if not todas:
        return Eleccion([], None)
    por_foco = sorted(todas, key=lambda c: c.foco, reverse=True)

    def _armar(grupo: list[Candidata], elegida: Candidata, ambigua: bool) -> Eleccion:
        lista = [elegida] + [c for c in grupo if c is not elegida]
        lista += [c for c in por_foco if c not in lista]
        lista = [c for c in lista[: maximo * 2] if _historial(c, raiz)][:maximo]  # solo las que tienen historial
        if elegida not in lista:
            elegida, ambigua = (lista[0] if lista else None), bool(lista)
        return Eleccion(lista, elegida, ambigua)

    tv = (titulo_ventana or "").strip().casefold()
    if tv and tv != "claude":
        iguales = [c for c in por_foco if c.titulo.strip().casefold() == tv]
        if iguales:
            log.info("contexto: sesión elegida por el título de su ventana")
            return _armar([], iguales[0], False)

    aparte = _en_ventana_aparte(estado)
    principales = [c for c in por_foco if c.id not in aparte and c.foco] or [c for c in por_foco if c.foco]
    if not principales:
        return _armar([], por_foco[0], True)
    tope = principales[0].foco
    grupo = sorted((c for c in principales if tope - c.foco <= EMPATE_MS),
                   key=lambda c: c.usuario, reverse=True)
    if len(grupo) == 1:
        log.info("contexto: sesión elegida por ser la enfocada en la app")
        return _armar(grupo, grupo[0], False)
    clave = frozenset(c.id for c in grupo)
    recordada = next((c for c in grupo if c.id == _RECORDADAS.get(clave)), None)
    if recordada:
        log.info("contexto: %d sesiones empatadas, uso la que elegiste antes", len(grupo))
        return _armar(grupo, recordada, False)
    log.info("contexto: %d sesiones empatadas, pregunto (por ahora la última en la que escribiste)", len(grupo))
    return _armar(grupo, grupo[0], True)


def recordar(eleccion: Eleccion | None, sesion_id: str):
    """Guarda (en memoria) qué sesión elegiste para ese grupo de empatadas."""
    if not eleccion or not eleccion.lista:
        return
    tope = max(c.foco for c in eleccion.lista)
    grupo = [c for c in eleccion.lista if tope - c.foco <= EMPATE_MS]
    if len(grupo) > 1:
        _RECORDADAS[frozenset(c.id for c in grupo)] = sesion_id


def texto_de(c: Candidata | None, raiz: Path = PROYECTOS) -> str:
    try:
        archivo = _historial(c, raiz) if c else None
        return formatear(analizar(archivo)) if archivo else ""
    except Exception:  # noqa: BLE001
        log.exception("no pude leer el contexto")
        return ""


def elegir_sesion(titulo_ventana: str = "", raiz: Path = PROYECTOS,
                  estado: Path = ESTADO_ESCRITORIO) -> Sesion | None:
    el = candidatas(titulo_ventana, raiz, estado)
    if el.elegida:
        return analizar(_historial(el.elegida, raiz))
    candidatas_jsonl = [analizar(f) for f in sesiones_recientes(raiz)]
    tv = (titulo_ventana or "").strip().lower()
    if tv:
        for s in candidatas_jsonl:
            if s.titulo and s.titulo.strip().lower() in tv:
                log.info("contexto: sesión elegida por título de ventana")
                return s
    # Sin datos de la app: no adivinamos. Mejor sin contexto que con el de otra conversación.
    log.info("contexto: no pude saber qué sesión tenés abierta; sigo sin contexto")
    return None


def formatear(s: Sesion) -> str:
    partes = []
    if s.titulo:
        partes.append(f"Título de la conversación: {s.titulo}")
    if s.carpeta:
        partes.append(f"Carpeta del proyecto: {s.carpeta}")
    if s.editados:
        rel = [_relativa(r, s.carpeta) for r in s.editados[-MAX_ARCHIVOS:]][::-1]
        partes.append("Archivos editados hace poco: " + ", ".join(rel))
    leidos = [r for r in s.leidos if r not in s.editados][-MAX_ARCHIVOS // 2:][::-1]
    if leidos:
        partes.append("Archivos leídos hace poco: " + ", ".join(_relativa(r, s.carpeta) for r in leidos))

    msgs = s.mensajes[-MAX_MENSAJES:]
    lineas = []
    for i, (quien, texto) in enumerate(msgs):
        es_ultimo_claude = quien == "Claude" and all(q != "Claude" for q, _ in msgs[i + 1:])
        if es_ultimo_claude:
            lineas.append(f"{quien} (último mensaje): {_recortar(texto, MAX_ULTIMO_CLAUDE, desde_el_final=True)}")
        else:
            lineas.append(f"{quien}: {_recortar(texto, MAX_POR_MENSAJE)}")
    if lineas:
        partes.append("Últimos mensajes:\n" + "\n\n".join(lineas))
    texto = "\n\n".join(partes)
    if len(texto) > MAX_TOTAL:
        texto = texto[:1500] + "\n…\n" + texto[-(MAX_TOTAL - 1500):]
    return texto


def leer_contexto(titulo_ventana: str = "", archivo: Path | None = None) -> str:
    try:
        s = analizar(archivo) if archivo else elegir_sesion(titulo_ventana)
    except Exception:  # noqa: BLE001
        log.exception("no pude leer el contexto")
        return ""
    return formatear(s) if s else ""
