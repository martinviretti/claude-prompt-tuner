"""Parseo de la respuesta del modelo (secciones con marcadores)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

M_ENTENDI = "<<<ENTENDI>>>"
M_PROMPT = "<<<PROMPT>>>"
M_ALTERNATIVA = "<<<ALTERNATIVA>>>"
M_FALTABA = "<<<FALTABA>>>"
M_PREGUNTAS = "<<<PREGUNTAS>>>"
MARCADORES = [M_ENTENDI, M_PROMPT, M_ALTERNATIVA, M_FALTABA, M_PREGUNTAS]
_NINGUNA = {"ninguna", "ninguna.", "none", "-"}


@dataclass
class Pregunta:
    texto: str
    opciones: list[str]


@dataclass
class Resultado:
    entendi: str = ""
    prompt: str = ""
    alternativa: str = ""
    etiqueta_alternativa: str = ""
    faltaba: list[str] = field(default_factory=list)
    preguntas: list[Pregunta] = field(default_factory=list)


def _seccion(crudo: str, marcador: str, parcial: bool = False) -> str | None:
    """Texto de una sección. Con `parcial`, tolera que la respuesta esté a medias."""
    i = crudo.find(marcador)
    if i < 0:
        return None
    resto = crudo[i + len(marcador):]
    fin = len(resto)
    for m in MARCADORES:
        j = resto.find(m)
        if 0 <= j < fin:
            fin = j
    resto = resto[:fin]
    if parcial and fin == len(crudo) - i - len(marcador):
        # No mostrar un marcador a medio escribir al final ("<<<FAL").
        k = resto.rfind("<<<")
        if k >= 0 and any(m.startswith(resto[k:].strip()) for m in MARCADORES):
            resto = resto[:k]
    return resto.strip("\n").strip()


def prompt_parcial(crudo: str) -> str:
    """La versión recomendada mientras todavía se está escribiendo."""
    return _seccion(crudo, M_PROMPT, parcial=True) or ""


def prompt_completo(crudo: str) -> str | None:
    """La versión recomendada, si ya terminó de escribirse (empezó otra sección después).

    Sirve para dejar pegar antes de que lleguen la alternativa y las preguntas.
    """
    i = crudo.find(M_PROMPT)
    if i < 0:
        return None
    resto = crudo[i + len(M_PROMPT):]
    if not any(m in resto for m in (M_ALTERNATIVA, M_FALTABA, M_PREGUNTAS)):
        return None
    return _seccion(crudo, M_PROMPT) or None


def entendi_parcial(crudo: str) -> str:
    if M_PROMPT not in crudo:
        return ""  # esperamos a que termine la frase
    return _seccion(crudo, M_ENTENDI) or ""


def parsear(crudo: str) -> Resultado:
    r = Resultado()
    if M_PROMPT not in crudo:
        # El modelo no respetó el formato: tomamos todo como prompt.
        r.prompt = crudo.strip()
        return r
    r.entendi = (_seccion(crudo, M_ENTENDI) or "").strip()
    r.prompt = _seccion(crudo, M_PROMPT) or ""

    alt = _seccion(crudo, M_ALTERNATIVA) or ""
    if alt.strip().lower() not in _NINGUNA:
        partes = re.split(r"^\s*---\s*$", alt, maxsplit=1, flags=re.M)
        if len(partes) == 2 and partes[1].strip():
            r.etiqueta_alternativa = partes[0].strip()[:40] or "Alternativa"
            r.alternativa = partes[1].strip()
        elif alt.strip():
            r.etiqueta_alternativa, r.alternativa = "Alternativa", alt.strip()
        if r.alternativa.strip() == r.prompt.strip():
            r.alternativa = r.etiqueta_alternativa = ""

    for linea in (_seccion(crudo, M_FALTABA) or "").splitlines():
        linea = linea.strip().lstrip("-•*").strip()
        if linea and linea.lower() not in _NINGUNA:
            r.faltaba.append(linea)
    r.faltaba = r.faltaba[:3]

    for linea in (_seccion(crudo, M_PREGUNTAS) or "").splitlines():
        linea = linea.strip()
        if not linea.startswith("?"):
            continue
        partes = [p.strip() for p in linea[1:].split("|")]
        partes = [p for p in partes if p]
        if len(partes) >= 2:
            r.preguntas.append(Pregunta(partes[0], partes[1:5]))
    r.preguntas = r.preguntas[:3]
    return r


def ya_estaba_bien(r: Resultado) -> bool:
    return any("ya estaba bien" in f.lower() for f in r.faltaba)


def huecos(texto: str) -> list[str]:
    return re.findall(r"\[[^\[\]\n]{2,80}\]", texto)
