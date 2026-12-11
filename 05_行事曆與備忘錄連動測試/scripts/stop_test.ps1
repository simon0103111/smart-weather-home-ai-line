$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
chcp 65001 | Out-Null

$TestRoot = Split-Path -Parent $PSScriptRoot
$PidFile = Join-Path $TestRoot "data\test_pids.json"

if (Test-Path $PidFile) {
    try {
        $pids = Get-Content $PidFile -Raw | ConvertFrom-Json
        foreach ($entry in @(
            @{ name = "測試網站伺服器"; id = $pids.server_pid },
            @{ name = "測試公開通道"; id = $pids.tunnel_pid }
        )) {
            if ($entry.id) {
                $proc = Get-Process -Id $entry.id -ErrorAction SilentlyContinue
                if ($proc) {
                    & taskkill /PID $entry.id /T /F 2>$null | Out-Null
                    Write-Host "  ✅ 已關閉 $($entry.name) [PID: $($entry.id)]" -ForegroundColor Green
                }
            }
        }
    } catch {}
    Remove-Item -Force $PidFile -ErrorAction SilentlyContinue
}
Write-Host "全部測試程式已關閉。" -ForegroundColor Cyan
