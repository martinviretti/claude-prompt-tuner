# Prueba si el CLI de Claude Code responde usando la sesion logueada (sin API key).
$sw = [System.Diagnostics.Stopwatch]::StartNew()
$out = "Reescribi mejor este prompt, devolve solo el prompt: 'arreglame el bug del login que no anda'" |
  claude -p --model sonnet --tools "" --strict-mcp-config --no-session-persistence `
    --system-prompt "Sos un mejorador de prompts. Responde breve." --output-format json 2>&1
$sw.Stop()
$out | Out-File -Encoding utf8 "$PSScriptRoot\probar-cli.out.txt"
"Tiempo: $($sw.Elapsed.TotalSeconds) s" | Out-File -Append -Encoding utf8 "$PSScriptRoot\probar-cli.out.txt"
Write-Host "Listo en $($sw.Elapsed.TotalSeconds) s"
