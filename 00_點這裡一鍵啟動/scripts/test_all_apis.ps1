$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
chcp 65001 | Out-Null
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$LaunchDir = Split-Path -Parent $PSScriptRoot
$PortableRoot = Split-Path -Parent $LaunchDir
$AppDir = Join-Path $PortableRoot "01_專案程式碼"
$venvPy = Join-Path $AppDir ".venv\Scripts\python.exe"

Set-Location $AppDir
if (Test-Path $venvPy) {
    & $venvPy "測試API連線.py"
} else {
    python "測試API連線.py"
}
