param(
    [switch]$NoBrowser
)

$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
chcp 65001 | Out-Null
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$LaunchDir = Split-Path -Parent $PSScriptRoot
$PortableRoot = Split-Path -Parent $LaunchDir
$AppDir = Join-Path $PortableRoot "01_專案程式碼"
$DataDir = Join-Path $AppDir "data"
$CfExe = Join-Path $PortableRoot "03_虛擬機與部署工具\安裝檔放這裡\cloudflared.exe"
$PidFile = Join-Path $DataDir "runtime_pids.json"
$PortFile = Join-Path $DataDir "runtime_port.txt"
$ServerLog = Join-Path $DataDir "server.log"
$TunnelLog = Join-Path $DataDir "cloudflared.log"
$UrlTxt = Join-Path $LaunchDir "目前公開網址_點我複製.txt"

New-Item -ItemType Directory -Force $DataDir | Out-Null

Write-Host "================================================================" -ForegroundColor Cyan
Write-Host "  智慧生活與模擬家居 × AI & LINE 推播 — 一鍵全自動啟動器" -ForegroundColor Cyan
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host "隨身硬碟位置：$PortableRoot`n" -ForegroundColor Gray

# 0. Stop any leftover background process trees from previous run
if (Test-Path $PidFile) {
    try {
        $oldPids = Get-Content $PidFile -Raw | ConvertFrom-Json
        foreach ($p in @($oldPids.server_pid, $oldPids.tunnel_pid)) {
            if ($p) { & taskkill /PID $p /T /F 2>$null | Out-Null }
        }
    } catch {}
    Remove-Item -Force $PidFile -ErrorAction SilentlyContinue
}
Remove-Item -Force $PortFile, $ServerLog, $TunnelLog -ErrorAction SilentlyContinue

# 1. Check / auto-repair Python .venv (handles drive letter change at school!)
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pyCmd) { $pyCmd = Get-Command py -ErrorAction SilentlyContinue }
if (-not $pyCmd) {
    Write-Host "[錯誤] 這台電腦尚未安裝 Python 3.10+！" -ForegroundColor Red
    Write-Host "請改用「03_一鍵建立或開啟Ubuntu虛擬機(F槽).bat」，或於此電腦安裝 Python。" -ForegroundColor Yellow
    exit 1
}

$venvPy = Join-Path $AppDir ".venv\Scripts\python.exe"
$needSetup = $false
if (-not (Test-Path $venvPy)) {
    $needSetup = $true
} else {
    & $venvPy -c "import flask, waitress, requests, apscheduler" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[自動修復] 偵測到更換電腦或磁碟代號，正在用隨身碟離線套件秒速重建 .venv ..." -ForegroundColor Yellow
        Remove-Item -Recurse -Force (Join-Path $AppDir ".venv") -ErrorAction SilentlyContinue
        $needSetup = $true
    }
}

if ($needSetup) {
    & $pyCmd.Source -m venv (Join-Path $AppDir ".venv")
    $wheelsDir = Join-Path $AppDir "wheels"
    if (Test-Path $wheelsDir) {
        & $venvPy -m pip install --no-index --find-links="$wheelsDir" -r (Join-Path $AppDir "requirements.txt") -q 2>$null
        if ($LASTEXITCODE -ne 0) {
            & $venvPy -m pip install --disable-pip-version-check -r (Join-Path $AppDir "requirements.txt") -q
        }
    } else {
        & $venvPy -m pip install --disable-pip-version-check -r (Join-Path $AppDir "requirements.txt") -q
    }
}
Write-Host "[1/3] Python 執行環境檢查完成！" -ForegroundColor Green

# 2. Start Auto-Reload Supervisor + Waitress/Flask backend in background
Write-Host "[2/3] 正在啟動網站後端、熱重載守護程式與排程引擎..." -ForegroundColor Yellow
$serverProc = Start-Process -FilePath $venvPy `
    -ArgumentList "run_hot_reload.py" `
    -WorkingDirectory $AppDir `
    -WindowStyle Hidden `
    -RedirectStandardOutput $ServerLog `
    -RedirectStandardError (Join-Path $DataDir "server_err.log") `
    -PassThru

$port = $null
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 500
    if ($serverProc.HasExited) {
        Write-Host "[錯誤] 伺服器啟動失敗，詳細錯誤如下：" -ForegroundColor Red
        Get-Content (Join-Path $DataDir "server_err.log") -ErrorAction SilentlyContinue
        exit 1
    }
    if (Test-Path $PortFile) {
        $cand = (Get-Content $PortFile -Raw).Trim()
        if ($cand -match '^\d+$') {
            try {
                $h = Invoke-RestMethod -Uri "http://127.0.0.1:$cand/health" -TimeoutSec 2
                if ($h.status -eq "ok") {
                    $port = $cand
                    break
                }
            } catch {}
        }
    }
}

if (-not $port) {
    Write-Host "[錯誤] 等待伺服器回應逾時，請查看 $DataDir\server_err.log" -ForegroundColor Red
    exit 1
}

$localUrl = "http://127.0.0.1:$port"
Write-Host "      ✅ 本機網站已啟動：$localUrl" -ForegroundColor Green

# Clear any stale public URL from previous session before creating new tunnel
try {
    Invoke-RestMethod -Uri "$localUrl/api/system/public-url" `
        -Method Post -ContentType "application/json" `
        -Body (@{ public_web_url = ""; auto_sync_webhook = $false } | ConvertTo-Json) | Out-Null
} catch {}

# 3. Launch FREE Cloudflare Tunnel (--protocol http2 bypasses school UDP firewalls) with retry + localhost.run fallback
$tunnelProc = $null
$publicUrl = ""

if (-not (Test-Path $CfExe)) {
    $cfCmd = Get-Command cloudflared -ErrorAction SilentlyContinue
    if ($cfCmd) { $CfExe = $cfCmd.Source }
}

if (Test-Path $CfExe) {
    Write-Host "[3/3] 正在啟動免費 Cloudflare 內網穿透 (HTTP/2 TCP 443，適用校園網路)..." -ForegroundColor Yellow
    $tunnelErr = Join-Path $DataDir "cloudflared_err.log"

    for ($attempt = 1; $attempt -le 2; $attempt++) {
        Remove-Item -Force $TunnelLog, $tunnelErr -ErrorAction SilentlyContinue
        $tunnelProc = Start-Process -FilePath $CfExe `
            -ArgumentList "tunnel", "--protocol", "http2", "--url", $localUrl `
            -WorkingDirectory $AppDir `
            -WindowStyle Hidden `
            -RedirectStandardOutput $TunnelLog `
            -RedirectStandardError $tunnelErr `
            -PassThru

        for ($i = 0; $i -lt 36; $i++) {
            Start-Sleep -Milliseconds 500
            foreach ($logPath in @($tunnelErr, $TunnelLog)) {
                if (Test-Path $logPath) {
                    $content = Get-Content $logPath -Raw -ErrorAction SilentlyContinue
                    if ($content -match '(https://[a-z0-9-]+\.trycloudflare\.com)') {
                        $publicUrl = $Matches[1]
                        break
                    }
                }
            }
            if ($publicUrl) { break }
            if ($tunnelProc.HasExited) { break }
        }
        if ($publicUrl) { break }
        if ($tunnelProc -and -not $tunnelProc.HasExited) {
            Stop-Process -Id $tunnelProc.Id -Force -ErrorAction SilentlyContinue
        }
        if ($attempt -lt 2) {
            Write-Host "      Cloudflare 暫忙，3 秒後自動重試一次..." -ForegroundColor Gray
            Start-Sleep -Seconds 3
        }
    }
}

# Free Fallback Tunnel: localhost.run via built-in Windows ssh.exe (zero install, zero account)
if (-not $publicUrl) {
    $sshCmd = Get-Command ssh -ErrorAction SilentlyContinue
    if ($sshCmd) {
        Write-Host "      改用免費備援內網穿透 (localhost.run HTTPS)..." -ForegroundColor Yellow
        $sshLog = Join-Path $DataDir "ssh_tunnel.log"
        $sshErr = Join-Path $DataDir "ssh_tunnel_err.log"
        Remove-Item -Force $sshLog, $sshErr -ErrorAction SilentlyContinue
        $tunnelProc = Start-Process -FilePath $sshCmd.Source `
            -ArgumentList "-o", "StrictHostKeyChecking=no", "-o", "ServerAliveInterval=30", "-R", "80:127.0.0.1:$port", "nokey@localhost.run" `
            -WorkingDirectory $AppDir `
            -WindowStyle Hidden `
            -RedirectStandardOutput $sshLog `
            -RedirectStandardError $sshErr `
            -PassThru

        for ($i = 0; $i -lt 30; $i++) {
            Start-Sleep -Milliseconds 500
            foreach ($logPath in @($sshLog, $sshErr)) {
                if (Test-Path $logPath) {
                    $content = Get-Content $logPath -Raw -ErrorAction SilentlyContinue
                    if ($content -match '(https://[a-z0-9-]+\.lhr\.life)') {
                        $publicUrl = $Matches[1]
                        break
                    }
                }
            }
            if ($publicUrl) { break }
            if ($tunnelProc.HasExited) { break }
        }
    }
}

# Save tracked PIDs so stop_all.ps1 can cleanly shut down everything before unplugging F:\
@{
    server_pid = $serverProc.Id
    tunnel_pid = if ($tunnelProc) { $tunnelProc.Id } else { $null }
    port       = $port
    public_url = $publicUrl
} | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

if ($publicUrl) {
    Write-Host "      正在等待公開 DNS 生效並自動同步至 LINE Webhook（約 10 秒）..." -ForegroundColor Yellow
    $webhookNote = ""
    try {
        $syncResp = Invoke-RestMethod -Uri "$localUrl/api/system/public-url" `
            -Method Post `
            -ContentType "application/json" `
            -TimeoutSec 40 `
            -Body (@{ public_web_url = $publicUrl; auto_sync_webhook = $true } | ConvertTo-Json)
        if ($syncResp.webhook.ok) {
            if ($syncResp.webhook.active) {
                $webhookNote = "✅ LINE Webhook 已自動更新並啟用，不用手動去後台貼網址了！"
            } else {
                $webhookNote = "⚠️ LINE Webhook 網址已自動更新，但請到 LINE Developers Console 把「Use webhook」開關打開（只需開一次）！"
            }
        } else {
            $webhookNote = "⚠️ LINE Webhook 自動同步回報：$($syncResp.webhook.detail)"
        }
    } catch {
        $webhookNote = "⚠️ 無法呼叫本機同步端點，可手動複製上方 Webhook 網址貼至 LINE 後台。"
    }

    $urlSummary = @"
================================================================
  目前有效公開網址（由免費 Cloudflare 內網穿透自動產生）
  ※ 手機瀏覽器直接開「公開網頁控制中心」就能遠端操作！
================================================================

1. 手機／公開網頁控制中心：
   $publicUrl

2. LINE Webhook URL（程式已自動幫你同步更新到 LINE 後台）：
   $publicUrl/callback

3. Wokwi ESP32 sketch.ino -> SERVER_URL（貼這個）：
   $publicUrl/api/home/status

4. 本機網址：
   $localUrl
================================================================
"@
    [System.IO.File]::WriteAllText($UrlTxt, $urlSummary, (New-Object System.Text.UTF8Encoding($true)))

    Write-Host "`n================================================================" -ForegroundColor Green
    Write-Host "  🎉 全部啟動成功！（網站 + 排程 + 免費內網穿透已連線）" -ForegroundColor Green
    Write-Host "================================================================" -ForegroundColor Green
    Write-Host "  本機控制中心：$localUrl"
    Write-Host "  手機公開網址：$publicUrl" -ForegroundColor Cyan
    Write-Host "  LINE Webhook：$publicUrl/callback" -ForegroundColor Yellow
    Write-Host "  Wokwi 同步  ：$publicUrl/api/home/status" -ForegroundColor Yellow
    Write-Host "  $webhookNote" -ForegroundColor Magenta
    Write-Host "================================================================" -ForegroundColor Green
    Write-Host "  ※ 剛啟動約等 10 秒讓 DNS 生效，即可在手機 LINE 輸入「天氣」「PM2.5」「我到家了」測試！"
    Write-Host "  ※ 拔除隨身硬碟前，請點「02_一鍵停止所有背景服務.bat」安全關閉！`n" -ForegroundColor Gray
} else {
    Write-Host "`n⚠️ 本機網站已啟動 ($localUrl)，但 Cloudflare 內網穿透暫時未取得網址（可能無外網）。" -ForegroundColor Yellow
    Write-Host "   您仍可直接使用本機網頁與內建 ESP32 模擬板！`n"
}

if (-not $NoBrowser) {
    Start-Process $localUrl
}
