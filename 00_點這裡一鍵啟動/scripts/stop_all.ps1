$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
chcp 65001 | Out-Null

$LaunchDir = Split-Path -Parent $PSScriptRoot
$PortableRoot = Split-Path -Parent $LaunchDir
$PidFile = Join-Path $PortableRoot "01_專案程式碼\data\runtime_pids.json"

Write-Host "================================================================" -ForegroundColor Cyan
Write-Host "  正在安全停止所有背景服務 (網站伺服器 + Cloudflare 內網穿透)" -ForegroundColor Cyan
Write-Host "================================================================`n" -ForegroundColor Cyan

$stopped = 0
if (Test-Path $PidFile) {
    try {
        $pids = Get-Content $PidFile -Raw | ConvertFrom-Json
        foreach ($entry in @(
            @{ name = "網站伺服器 (Python)"; id = $pids.server_pid },
            @{ name = "內網穿透 (cloudflared)"; id = $pids.tunnel_pid }
        )) {
            if ($entry.id) {
                $proc = Get-Process -Id $entry.id -ErrorAction SilentlyContinue
                if ($proc) {
                    & taskkill /PID $entry.id /T /F 2>$null | Out-Null
                    Write-Host "  ✅ 已關閉 $($entry.name) [PID: $($entry.id)]" -ForegroundColor Green
                    $stopped++
                }
            }
        }
    } catch {}
    Remove-Item -Force $PidFile -ErrorAction SilentlyContinue
}

if ($stopped -eq 0) {
    Write-Host "  目前沒有正在背景執行的專案服務。" -ForegroundColor Gray
} else {
    Write-Host "`n全部服務已安全關閉！現在可以安心退出隨身硬碟了。" -ForegroundColor Green
}
