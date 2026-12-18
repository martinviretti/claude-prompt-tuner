"""Corre los casos de casos.json contra el motor real y chequea reglas concretas.

Uso: python herramientas/evaluar.py [salida.json] [id1,id2,...]
"""
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
from prompt_tuner import formato  # noqa: E402
from prompt_tuner.motor import Motor  # noqa: E402

CASOS = json.loads((RAIZ / "herramientas" / "casos.json").read_text(encoding="utf-8"))
RELLENO = ["causa raíz", "causa raiz", "paso a paso", "sé minucioso", "no rompas", "root cause",
           "step by step", "reproducilo", "asumí que estoy aprendiendo", "archify"]


def palabras(t: str) -> int:
    return len(re.findall(r"\S+", t))


def chequear(caso: dict, r: formato.Resultado) -> list[str]:
    e = caso.get("espera", {})
    fallas = []
    if not r.prompt.strip():
        return ["sin prompt"]
    if not r.entendi:
        fallas.append("sin 'entendí'")
    n_pal = palabras(r.prompt)
    tope = e.get("max_palabras") or (60 if palabras(caso["borrador"]) < 15 else 100)
    if n_pal > tope:
        fallas.append(f"{n_pal} palabras (tope {tope})")
    ratio = n_pal / max(1, palabras(caso["borrador"]))
    lim = e.get("max_ratio")
    if lim and ratio > lim and n_pal > 40:
        fallas.append(f"largo x{ratio:.1f} (máx x{lim})")
    for m in e.get("menciona", []):
        if m.lower() not in (r.prompt + r.alternativa).lower():
            fallas.append(f"no menciona '{m}'")
    for m in e.get("no_menciona", []) + RELLENO:
        if m.lower() in r.prompt.lower():
            fallas.append(f"incluye '{m}'")
    n = len(r.preguntas)
    if n > e.get("preguntas_max", 3):
        fallas.append(f"{n} preguntas")
    if n < e.get("preguntas_min", 0) and not formato.huecos(r.prompt):
        fallas.append("faltó preguntar")
    if e.get("ya_estaba_bien") and not formato.ya_estaba_bien(r):
        fallas.append("no reconoció que estaba bien")
    if len(formato.huecos(r.prompt)) > 2:
        fallas.append(f"{len(formato.huecos(r.prompt))} huecos")
    if e.get("idioma") == "en" and re.search(r"\b(el|la|que|los|para)\b", r.prompt):
        fallas.append("cambió de idioma")
    for p in r.preguntas:
        if any(len(o.split()) > 6 for o in p.opciones):
            fallas.append("opción larga")
            break
    return fallas


def correr(caso: dict, motor: Motor) -> dict:
    t0 = time.monotonic()
    try:
        crudo = motor.mejorar(caso["borrador"], caso.get("contexto", ""), destino=caso["destino"])
    except Exception as ex:  # noqa: BLE001
        return {"id": caso["id"], "fallas": [f"error: {ex}"], "seg": 0}
    r = formato.parsear(crudo)
    return {
        "id": caso["id"], "seg": round(time.monotonic() - t0, 1), "fallas": chequear(caso, r),
        "entendi": r.entendi, "prompt": r.prompt, "alternativa": r.alternativa,
        "etiqueta": r.etiqueta_alternativa, "faltaba": r.faltaba,
        "preguntas": [[p.texto, *p.opciones] for p in r.preguntas], "crudo": crudo,
    }


def main():
    salida = Path(sys.argv[1]) if len(sys.argv) > 1 else RAIZ / "herramientas" / "resultados.json"
    casos = CASOS
    if len(sys.argv) > 2:
        ids = set(sys.argv[2].split(","))
        casos = [c for c in CASOS if c["id"] in ids]
    def uno(c):
        m = Motor()
        try:
            return correr(c, m)
        finally:
            m.cerrar()

    # Cada pedido usa su propio proceso de Claude Code: corremos 4 a la vez.
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(uno, casos))
    ok = sum(1 for r in res if not r["fallas"])
    for r in res:
        estado = "OK " if not r["fallas"] else "MAL"
        print(f"{estado} {r['id']:<20} {r['seg']:>5}s  {'; '.join(r['fallas'])}")
    print(f"\n{ok}/{len(res)} casos sin fallas")
    salida.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print("detalle:", salida)


if __name__ == "__main__":
    main()
