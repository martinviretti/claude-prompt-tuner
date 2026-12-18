# Instala Prompt Tuner para tu usuario (sin admin): dependencias, accesos directos e inicio con Windows.
#   .\instalar.ps1              instala y lo abre
#   .\instalar.ps1 -SinInicio   instala sin arrancar con Windows
#   .\instalar.ps1 -Desinstalar saca los accesos directos y lo cierra
param([switch]$SinInicio, [switch]$Desinstalar)
$ErrorActionPreference = "Stop"
$raiz = $PSScriptRoot
$menu = Join-Path ([Environment]::GetFolderPath("Programs")) "Prompt Tuner.lnk"
$inicio = Join-Path ([Environment]::GetFolderPath("Startup")) "Prompt Tuner.lnk"
$pyw = Join-Path $raiz ".venv\Scripts\pythonw.exe"
# Accesos directos de cuando se llamaba Afinador.
$viejos = @((Join-Path ([Environment]::GetFolderPath("Programs")) "Afinador.lnk"), (Join-Path ([Environment]::GetFolderPath("Startup")) "Afinador.lnk"))
Remove-Item $viejos -ErrorAction SilentlyContinue

function Cerrar-PromptTuner {
    $venv = Join-Path $raiz ".venv"
    Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" |
        Where-Object { ($_.CommandLine -like "*-m prompt_tuner*" -or $_.CommandLine -like "*-m afinador*") -or ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($venv)) } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
}

if ($Desinstalar) {
    Cerrar-PromptTuner
    Remove-Item $menu, $inicio -ErrorAction SilentlyContinue
    Write-Host "Prompt Tuner desinstalado (la carpeta del proyecto queda como esta)."
    return
}

Cerrar-PromptTuner
Start-Sleep -Milliseconds 500
Push-Location $raiz
try {
    # Si el entorno quedo apuntando a un Python que ya no existe, se rehace.
    $py = Join-Path $raiz ".venv\Scripts\python.exe"
    if (Test-Path $py) {
        $sano = $true
        try { & $py -c "import sys" 2>$null; if ($LASTEXITCODE -ne 0) { $sano = $false } } catch { $sano = $false }
        if (-not $sano) { Remove-Item -Recurse -Force (Join-Path $raiz ".venv") }
    }
    uv sync --no-dev --python-preference only-system
    if ($LASTEXITCODE -ne 0) { throw "uv sync fallo" }
    & (Join-Path $raiz ".venv\Scripts\python.exe") -c "from prompt_tuner.icono import imagen_icono; imagen_icono(256).save('prompt_tuner/prompt_tuner.ico', sizes=[(16,16),(32,32),(48,48),(256,256)])"
} finally { Pop-Location }

$shell = New-Object -ComObject WScript.Shell
$destinos = @($menu)
if (-not $SinInicio) { $destinos += $inicio }
foreach ($d in $destinos) {
    $lnk = $shell.CreateShortcut($d)
    $lnk.TargetPath = $pyw
    $lnk.Arguments = "-m prompt_tuner"
    $lnk.WorkingDirectory = $raiz
    $lnk.IconLocation = (Join-Path $raiz "prompt_tuner\prompt_tuner.ico")
    $lnk.Description = "Prompt Tuner para Claude (Ctrl+Space)"
    $lnk.Save()
}

Cerrar-PromptTuner
Start-Process -FilePath $pyw -ArgumentList "-m prompt_tuner" -WorkingDirectory $raiz
Write-Host "Listo. Prompt Tuner quedo en la bandeja. En Claude, apreta Ctrl+Space."
if (-not $SinInicio) { Write-Host "Arranca solo al iniciar Windows." }
