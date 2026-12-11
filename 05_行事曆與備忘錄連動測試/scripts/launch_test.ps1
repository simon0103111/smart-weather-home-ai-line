$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
chcp 65001 | Out-Null

$TestRoot = Split-Path -Parent $PSScriptRoot
$PortableRoot = Split-Path -Parent $TestRoot
$ToolInstallDir = Join-Path $PortableRoot "03_虛擬機與部署工具\安裝檔放這裡"
$PortPyExe = Join-Path $ToolInstallDir "python_portable\python.exe"
$VenvPyExe = Join-Path $PortableRoot "01_專案程式碼\.venv\Scripts\python.exe"
$DataDir = Join-Path $TestRoot "data"
$EnvFile = Join-Path $TestRoot ".env"
$PidFile = Join-Path $DataDir "test_pids.json"
$TunnelTxt = Join-Path $DataDir "tunnel_url.txt"
$UrlShareTxt = Join-Path $TestRoot "目前手機測試網址.txt"
$LogOut = Join-Path $DataDir "test_server.log"
$LogTunnel = Join-Path $DataDir "test_tunnel.log"

New-Item -ItemType Directory -Force $DataDir | Out-Null

# Read key=val from .env safely
$envMap = @{}
if (Test-Path $EnvFile) {
    foreach ($line in Get-Content $EnvFile -Encoding UTF8) {
        if ($line -match '^\s*([A-Z0-9_]+)\s*=\s*"?([^"\r\n#]*)"?') {
            $envMap[$Matches[1]] = $Matches[2].Trim()
        }
    }
}

# Pick free port (default 8090)
$port = 8090
if ($envMap["TEST_PORT"] -match '^\d+$') { $port = [int]$envMap["TEST_PORT"] }
foreach ($cand in @($port, 8090, 8091, 18090)) {
    try {
        $l = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $cand)
        $l.Start(); $l.Stop()
        $port = $cand
        break
    } catch {}
}

# Stop previous test run if any
if (Test-Path $PidFile) {
    try {
        $old = Get-Content $PidFile -Raw | ConvertFrom-Json
        foreach ($p in @($old.server_pid, $old.tunnel_pid)) {
            if ($p) { & taskkill /PID $p /T /F 2>$null | Out-Null }
        }
    } catch {}
}

# Choose Python runtime (no VM required for standalone test!)
$pyExe = if (Test-Path $PortPyExe) { $PortPyExe } elseif (Test-Path $VenvPyExe) { $VenvPyExe } else { (Get-Command python -ErrorAction SilentlyContinue).Source }
if (-not $pyExe) {
    Write-Host "[錯誤] 找不到 Python 執行檔，請確認 03_虛擬機與部署工具\安裝檔放這裡\python_portable 是否存在。" -ForegroundColor Red
    exit 1
}

Write-Host "========================================================================" -ForegroundColor Cyan
Write-Host "  📅 行事曆與 iPhone 備忘錄連動「獨立測試程式」（本機免開虛擬機）" -ForegroundColor Cyan
Write-Host "========================================================================" -ForegroundColor Cyan

# Start Waitress Flask test server
$env:TEST_PORT = "$port"
Remove-Item -Force $TunnelTxt -ErrorAction SilentlyContinue
$srvProc = Start-Process -FilePath $pyExe `
    -ArgumentList (Join-Path $TestRoot "app.py") `
    -WorkingDirectory $TestRoot `
    -RedirectStandardOutput $LogOut `
    -RedirectStandardError (Join-Path $DataDir "test_server_err.log") `
    -WindowStyle Hidden `
    -PassThru

$ready = $false
for ($i = 0; $i -lt 25; $i++) {
    try {
        $h = Invoke-RestMethod -Uri "http://127.0.0.1:$port/health" -TimeoutSec 2
        if ($h.status -eq "ok") { $ready = $true; break }
    } catch {}
    Start-Sleep -Milliseconds 600
}
if (-not $ready) {
    Write-Host "[錯誤] 測試伺服器啟動逾時，請檢查 data\test_server_err.log" -ForegroundColor Red
    exit 1
}
Write-Host "  ✅ 測試伺服器已啟動：http://127.0.0.1:$port" -ForegroundColor Green

# Start Tunnel: prefer ngrok static domain if configured in .env, else auto cloudflared
$ngrokTok = ($envMap["NGROK_AUTHTOKEN"] | Out-String).Trim()
$ngrokDom = (($envMap["NGROK_DOMAIN"] | Out-String).Trim() -replace '^https?://', '').TrimEnd('/')
$publicUrl = ""
$tunnelPid = $null

if ($ngrokTok -and $ngrokDom) {
    Write-Host "  🌐 偵測到 ngrok 固定網域設定：$ngrokDom" -ForegroundColor Yellow
    $ngrokExe = (Get-Command ngrok -ErrorAction SilentlyContinue).Source
    if (-not $ngrokExe) {
        $candNgrok = Join-Path $ToolInstallDir "ngrok.exe"
        if (Test-Path $candNgrok) { $ngrokExe = $candNgrok }
    }
    if (-not $ngrokExe) {
        Write-Host "     ↳ 正在自動下載免安裝 ngrok.exe 至隨身碟工具夾..." -ForegroundColor Yellow
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $zipPath = Join-Path $env:TEMP "ngrok_dl_$PID.zip"
        Invoke-WebRequest -Uri "https://bin.equinox.io/c/bNyj1mQVY4c/ngrok-v3-stable-windows-amd64.zip" -OutFile $zipPath -UseBasicParsing
        Expand-Archive -Path $zipPath -DestinationPath $ToolInstallDir -Force
        Remove-Item -Force $zipPath -ErrorAction SilentlyContinue
        $ngrokExe = Join-Path $ToolInstallDir "ngrok.exe"
    }
    if ($ngrokExe -and (Test-Path $ngrokExe)) {
        & $ngrokExe config add-authtoken $ngrokTok 2>$null | Out-Null
        $tProc = Start-Process -FilePath $ngrokExe `
            -ArgumentList @("http", "--url=$ngrokDom", "$port", "--log=stdout") `
            -RedirectStandardOutput $LogTunnel `
            -RedirectStandardError (Join-Path $DataDir "test_tunnel_err.log") `
            -WindowStyle Hidden `
            -PassThru
        $tunnelPid = $tProc.Id
        $publicUrl = "https://$ngrokDom"
        Set-Content -Path $TunnelTxt -Value $publicUrl -Encoding UTF8
    }
}

if (-not $publicUrl) {
    $cfExe = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
    if (-not $cfExe) {
        $candCf = Join-Path $ToolInstallDir "cloudflared.exe"
        if (Test-Path $candCf) { $cfExe = $candCf }
    }
    if ($cfExe -and (Test-Path $cfExe)) {
        Write-Host "  🌐 未設定 ngrok 固定網域，改用免費 cloudflared 臨時公開網址（立即可用 iPhone 實測！）..." -ForegroundColor Yellow
        Remove-Item -Force $LogTunnel, (Join-Path $DataDir "test_tunnel_err.log") -ErrorAction SilentlyContinue
        $tProc = Start-Process -FilePath $cfExe `
            -ArgumentList @("tunnel", "--no-autoupdate", "--protocol", "http2", "--url", "http://127.0.0.1:$port") `
            -RedirectStandardOutput $LogTunnel `
            -RedirectStandardError (Join-Path $DataDir "test_tunnel_err.log") `
            -WindowStyle Hidden `
            -PassThru
        $tunnelPid = $tProc.Id
        for ($i = 0; $i -lt 30; $i++) {
            foreach ($lf in @($LogTunnel, (Join-Path $DataDir "test_tunnel_err.log"))) {
                if (Test-Path $lf) {
                    $raw = Get-Content $lf -Raw -ErrorAction SilentlyContinue
                    if ($raw -match 'https://[a-z0-9\-]+\.trycloudflare\.com') {
                        $publicUrl = $Matches[0]
                        break
                    }
                }
            }
            if ($publicUrl) { break }
            Start-Sleep -Seconds 1
        }
        if ($publicUrl) {
            Set-Content -Path $TunnelTxt -Value $publicUrl -Encoding UTF8
        }
    }
}

@{
    server_pid = $srvProc.Id
    tunnel_pid = $tunnelPid
    port       = $port
    public_url = $publicUrl
} | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

$redirectUri = if ($publicUrl) { "$publicUrl/auth/google/callback" } else { "http://127.0.0.1:$port/auth/google/callback" }
$summary = @"
========================================================================
  📅 行事曆與 iPhone 備忘錄連動測試站（上線中）
========================================================================
1. 電腦瀏覽器開啟：
   http://127.0.0.1:$port

2. 手機 Safari 開啟（複製貼到手機 LINE 點開即可實測！）：
   $publicUrl

3. Google Cloud OAuth 重新導向 URI（測試用）：
   $redirectUri

4. iPhone 備忘錄捷徑專用 JSON 網址：
   $publicUrl/api/ios-notes.json
========================================================================
"@
[System.IO.File]::WriteAllText($UrlShareTxt, $summary, (New-Object System.Text.UTF8Encoding($true)))

Write-Host "`n$summary" -ForegroundColor Green
Start-Process "http://127.0.0.1:$port"
