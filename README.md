# Prompt Tuner

Mejora tus prompts para Claude con un atajo. Escribís (o dictás) en la caja de Claude,
apretás **Ctrl+Space** y aparece un popup con:

- **qué entendió** que querés, en una frase, para que confirmes que captó la intención,
- la **versión recomendada** (editable, con los cambios resaltados) y, cuando aporta algo,
  una **alternativa** (otra interpretación o enfoque, por ejemplo "primero un plan"),
- qué le faltaba a tu prompt (para aprender),
- hasta 3 preguntas con botones y "Otra…" para escribir tu respuesta. Podés contestar
  varias: al segundo se ajusta la versión que estás viendo (no se rehace de cero),
- los **huecos** `[así]` resaltados: Tab salta al siguiente y queda seleccionado para
  reemplazarlo. Si quedan huecos, Enter avisa antes de pegar.

| Tecla | Qué hace |
|---|---|
| Enter | pega la versión en la caja de Claude |
| Ctrl+Enter | pega y envía |
| Ctrl+1 / Ctrl+2 | recomendada / alternativa |
| Tab / Shift+Tab | siguiente / anterior hueco |
| Shift+Enter | salto de línea dentro del popup |
| Ctrl+Space (en el popup) | pulir lo que editaste |
| Esc | cierra sin tocar nada |

El criterio sale de las guías oficiales de Anthropic (Claude Code best practices y
prompting best practices): nombrar lo concreto, decir cómo se verifica, restricciones
reales, nada de instrucciones de proceso que Claude ya sigue solo, corto y en tu voz.

Si la caja está vacía, el popup se abre igual para que escribas ahí.

## Cómo funciona

- **Motor:** usa tu sesión de Claude Code, no una API key. Lanza el
  CLI `claude -p` con Sonnet 5.5, esfuerzo bajo, sin herramientas, sin hooks, sin MCP y
  sin guardar sesión. Deja siempre un proceso "precalentado" para no pagar el arranque
  del CLI (unos segundos) cada vez que apretás el atajo.
- **Atajo:** se registra con la API normal de Windows (`RegisterHotKey`) solo mientras la
  app de Claude o una pestaña de claude.ai está adelante. En el resto de los programas,
  Ctrl+Space sigue funcionando como siempre. No hay ganchos de teclado.
- **Caja:** selecciona todo y copia (Ctrl+A, Ctrl+C), y al final restaura tu portapapeles.
  Solo manda teclas si Claude está realmente al frente.
- **Contexto:** en la app de escritorio lee la conversación de Claude Code
  (`~/.claude/projects/`): título, carpeta, archivos editados y leídos hace poco y los
  últimos mensajes (el último de Claude completo). Así entiende "dale hacelo" o "lo de
  antes". Si la sesión está en una ventana aparte, la reconoce por el título de la
  ventana; en la ventana principal, por la que la app marcó como enfocada. Arriba del
  popup dice de qué conversación tomó el contexto ("Contexto: …"): un clic deja elegir
  otra (o ninguna) y rehace la versión. Si no puede saber cuál es (varias empatadas),
  muestra la lista abierta y recuerda lo que elijas mientras siga abierta la misma
  combinación de conversaciones. Se apaga con `usar_contexto_de_sesion: false`.
- **Velocidad:** podés pegar (Enter) apenas termina de escribirse la versión
  recomendada (~2 s); la alternativa y las preguntas siguen llegando atrás. El proceso
  precalentado se renueva solo de fondo cada 20 min, así nunca arrancás en frío.
- **Sin tu CLAUDE.md:** el motor corre con `--setting-sources ""` para no copiar tus
  preferencias dentro del prompt (el Claude de destino ya las conoce).
- **Privacidad:** el texto viaja solo a Claude con tu misma cuenta. El registro
  (`%LOCALAPPDATA%\PromptTuner\prompt-tuner.log`) guarda tiempos y errores, nunca tus prompts.

## Instalar

```powershell
.\instalar.ps1
```

Crea el acceso directo en el menú Inicio, lo agrega al inicio de Windows y lo abre.
`-SinInicio` para que no arranque solo; `-Desinstalar` para sacarlo.

Requisito: Claude Code logueado. Si el popup dice que no hay sesión válida:

```powershell
claude auth login
```

## Configuración

Desde el icono de la bandeja → Configuración (`%LOCALAPPDATA%\PromptTuner\config.json`):

```json
{ "modelo": "claude-sonnet-5-5", "esfuerzo": "low", "usar_contexto_de_sesion": true }
```

El criterio de "buen prompt" está en `prompt_tuner/prompt_sistema.md`: editalo para
ajustar cómo mejora.

## Límites conocidos

- No funciona con Claude Code dentro de una terminal (ahí la caja no es un campo de texto).
- Si cerraste la ventana aparte de una sesión, puede quedar empatada con la de la
  ventana principal: ahí el popup pregunta (una vez) de cuál tomar el contexto.
- Del portapapeles se restaura solo el texto (si tenías una imagen copiada, se pierde).

## Desarrollo

```powershell
uv run pytest
uv run python herramientas/prueba_e2e.py captura.png   # mecánica completa con motor simulado (cerrá Prompt Tuner instalado antes; dejá ~8 s entre corridas)
uv run python herramientas/evaluar.py                  # 12 borradores reales contra el motor; chequea largo, relleno, idioma, preguntas
```

El popup es una ventana web (WebView2 vía pywebview): el diseño está en
`prompt_tuner/ui/popup.html` (sigue el tema claro/oscuro de Windows). Se arrastra desde el
encabezado y recuerda la posición relativa a la ventana de Claude.

