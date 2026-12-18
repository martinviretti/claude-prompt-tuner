import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from prompt_tuner import contexto, formato  # noqa: E402
from prompt_tuner.motor import armar_mensaje, _entorno_limpio  # noqa: E402

CRUDO = """<<<PROMPT>>>
Arreglá el bug del login en `auth/login.py`: con usuario válido devuelve 500.
Listo = el test `test_login_ok` pasa.
<<<FALTABA>>>
- No decía qué archivo
- Faltaba cómo verificar
<<<PREGUNTAS>>>
? ¿Dónde ves el error? | En el navegador | En los tests | En los logs
"""


def test_parsear_completo():
    r = formato.parsear(CRUDO)
    assert r.prompt.startswith("Arreglá el bug")
    assert r.faltaba == ["No decía qué archivo", "Faltaba cómo verificar"]
    assert len(r.preguntas) == 1
    assert r.preguntas[0].opciones == ["En el navegador", "En los tests", "En los logs"]


def test_parsear_sin_preguntas():
    r = formato.parsear(CRUDO.split("<<<PREGUNTAS>>>")[0] + "<<<PREGUNTAS>>>\nninguna\n")
    assert r.preguntas == []


def test_parsear_sin_formato():
    assert formato.parsear("  solo texto  ").prompt == "solo texto"


def test_prompt_parcial_corta_marcador_a_medias():
    assert formato.prompt_parcial("<<<PROMPT>>>\nHola mundo\n<<<FAL") == "Hola mundo"
    assert formato.prompt_parcial("<<<PROMPT>>>\nHola") == "Hola"
    assert formato.prompt_parcial("<<<PRO") == ""


def test_mensaje_incluye_respuestas_y_contexto():
    m = armar_mensaje("arreglá el login", "Persona: hola", [("¿Dónde?", "En los tests")])
    assert "<contexto>" in m and "<borrador>" in m and "En los tests" in m


def test_entorno_limpio_saca_api_key(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("CLAUDECODE", "1")
    env = _entorno_limpio()
    assert "ANTHROPIC_API_KEY" not in env and "CLAUDECODE" not in env


def _sesion(carpeta, nombre, filas, titulo=None):
    f = carpeta / nombre
    if titulo:
        filas = filas + [{"type": "custom-title", "customTitle": titulo}]
    f.write_text("\n".join(json.dumps(x) for x in filas), encoding="utf-8")
    return f


ESPERANDO = [
    {"type": "user", "cwd": "C:\\proyecto", "message": {"role": "user", "content": "armá el login"}},
    {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "text", "text": "Voy a editar"},
        {"type": "tool_use", "name": "Edit", "input": {"file_path": "C:\\proyecto\\src\\auth.py"}}]}},
    {"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "content": "x"}]}},
    {"type": "user", "message": {"role": "user", "content": "<system-reminder>no</system-reminder>"}},
    {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "text", "text": "Listo, toqué auth.py. ¿Sigo con los tests?"}]}},
]
TRABAJANDO = [
    {"type": "user", "cwd": "C:\\otro", "message": {"role": "user", "content": "corré todo"}},
    {"type": "assistant", "message": {"role": "assistant", "content": [
        {"type": "tool_use", "name": "Bash", "input": {"command": "npm test"}}]}},
]


def test_contexto_lee_ultimos_mensajes(tmp_path):
    carpeta = tmp_path / "C--proyecto"
    carpeta.mkdir()
    f = _sesion(carpeta, "abc.jsonl", ESPERANDO)
    s = contexto.analizar(f)
    assert s.esperando
    ctx = contexto.formatear(s)
    assert "Carpeta del proyecto: C:\\proyecto" in ctx
    assert "Archivos editados hace poco: src/auth.py" in ctx
    assert "Persona: armá el login" in ctx
    assert "Claude (último mensaje): Listo, toqué auth.py. ¿Sigo con los tests?" in ctx
    assert "system-reminder" not in ctx and "tool_result" not in ctx


def test_elige_la_enfocada_en_la_app(tmp_path):
    proyectos = tmp_path / "projects"
    carpeta = proyectos / "C--p"
    carpeta.mkdir(parents=True)
    a = _sesion(carpeta, "aaa.jsonl", ESPERANDO, titulo="Login nuevo")
    _sesion(carpeta, "bbb.jsonl", TRABAJANDO, titulo="Tests")
    estado = tmp_path / "estado" / "u" / "org"
    estado.mkdir(parents=True)
    (estado / "local_1.json").write_text(json.dumps({"cliSessionId": "bbb", "lastFocusedAt": 100}), encoding="utf-8")
    (estado / "local_2.json").write_text(json.dumps({"cliSessionId": "aaa", "lastFocusedAt": 200}), encoding="utf-8")
    (estado / "local_3.json").write_text(json.dumps({"cliSessionId": "bbb", "lastFocusedAt": 900, "isArchived": True}), encoding="utf-8")
    s = contexto.elegir_sesion("", proyectos, tmp_path / "estado")
    assert s.archivo == a


def test_sin_datos_de_la_app_no_adivina(tmp_path):
    proyectos = tmp_path / "projects"
    carpeta = proyectos / "C--p"
    carpeta.mkdir(parents=True)
    _sesion(carpeta, "a.jsonl", ESPERANDO, titulo="Login nuevo")
    assert contexto.elegir_sesion("", proyectos, tmp_path / "no-existe") is None
    assert contexto.elegir_sesion("Login nuevo - Claude", proyectos, tmp_path / "no-existe").titulo == "Login nuevo"


def test_formato_nuevo_con_alternativa():
    crudo = ("<<<ENTENDI>>>\nQuerés X.\n<<<PROMPT>>>\nHacé X.\n<<<ALTERNATIVA>>>\nPrimero un plan\n---\n"
             "Proponé un plan para X.\n<<<FALTABA>>>\n- Faltaba Y\n<<<PREGUNTAS>>>\nninguna\n")
    r = formato.parsear(crudo)
    assert r.entendi == "Querés X." and r.prompt == "Hacé X."
    assert r.etiqueta_alternativa == "Primero un plan" and r.alternativa == "Proponé un plan para X."
    assert formato.entendi_parcial("<<<ENTENDI>>>\nQuerés") == ""
    assert formato.prompt_parcial(crudo[:60]).startswith("Hacé")


def test_alternativa_ninguna_y_huecos():
    r = formato.parsear("<<<PROMPT>>>\nMandá [fecha]\n<<<ALTERNATIVA>>>\nninguna\n<<<FALTABA>>>\n- Ya estaba bien, solo retoques.")
    assert r.alternativa == "" and formato.ya_estaba_bien(r)
    assert formato.huecos(r.prompt) == ["[fecha]"]


def test_mensaje_modos():
    m = armar_mensaje("borr", "", [("¿P?", "R")], destino="chat", modo="ajustar", base="vers")
    assert "<version_actual>" in m and "claude.ai" in m and "¿P? -> R" in m
    assert "editó" in armar_mensaje("x", modo="pulir")


def _app_estado(tmp_path, sesiones, popouts=()):
    """Arma claude-code-sessions/<cuenta>/<org>/local_*.json y session-popouts.json."""
    raiz_estado = tmp_path / "Claude" / "claude-code-sessions"
    org = raiz_estado / "cuenta" / "org"
    org.mkdir(parents=True)
    for sid, d in sesiones.items():
        (org / f"{sid}.json").write_text(json.dumps({"sessionId": sid, **d}), encoding="utf-8")
    (raiz_estado.parent / "session-popouts.json").write_text(json.dumps(
        {"windows": [{"kind": "session", "key": k} for k in popouts]}), encoding="utf-8")
    return raiz_estado


def _proyectos(tmp_path, *nombres):
    carpeta = tmp_path / "projects" / "C--p"
    carpeta.mkdir(parents=True)
    for n in nombres:
        _sesion(carpeta, f"{n}.jsonl", ESPERANDO)
    return tmp_path / "projects"


def test_empate_de_foco_descarta_ventanas_aparte(tmp_path):
    proyectos = _proyectos(tmp_path, "a", "b", "c")
    estado = _app_estado(tmp_path, {
        "local_a": {"cliSessionId": "a", "title": "Login", "lastFocusedAt": 1000, "latestUserFrameAt": 5},
        "local_b": {"cliSessionId": "b", "title": "Tests", "lastFocusedAt": 1001, "latestUserFrameAt": 9},
        "local_c": {"cliSessionId": "c", "title": "Vieja", "lastFocusedAt": -60000},
    }, popouts=["local_b"])
    el = contexto.candidatas("Claude", proyectos, estado)
    assert el.elegida.id == "local_a" and not el.ambigua
    # En la ventana aparte, la ventana tiene el título de la sesión.
    assert contexto.candidatas("Tests", proyectos, estado).elegida.id == "local_b"


def test_empate_sin_ventanas_aparte_pregunta_y_recuerda(tmp_path):
    contexto._RECORDADAS.clear()
    proyectos = _proyectos(tmp_path, "a", "b")
    estado = _app_estado(tmp_path, {
        "local_a": {"cliSessionId": "a", "title": "Login", "lastFocusedAt": 1000, "latestUserFrameAt": 5},
        "local_b": {"cliSessionId": "b", "title": "Tests", "lastFocusedAt": 1001, "latestUserFrameAt": 9},
    })
    el = contexto.candidatas("Claude", proyectos, estado)
    assert el.ambigua and el.elegida.id == "local_b"  # la última en la que escribiste
    assert [c.id for c in el.lista] == ["local_b", "local_a"]
    contexto.recordar(el, "local_a")
    el2 = contexto.candidatas("Claude", proyectos, estado)
    assert el2.elegida.id == "local_a" and not el2.ambigua
    assert "Persona: armá el login" in contexto.texto_de(el2.elegida, proyectos)


def test_prompt_completo_solo_cuando_empieza_otra_seccion():
    a_medias = "<<<ENTENDI>>>\nx\n<<<PROMPT>>>\nArreglá el login"
    assert formato.prompt_completo(a_medias) is None
    assert formato.prompt_completo(a_medias + "\n<<<ALTER") is None
    assert formato.prompt_completo(a_medias + "\n<<<ALTERNATIVA>>>\nnin") == "Arreglá el login"
