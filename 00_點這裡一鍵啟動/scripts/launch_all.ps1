param(
    [switch]$NoBrowser
)

$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
chcp 65001 | Out-Null

$LaunchDir = Split-Path -Parent $PSScriptRoot
$PortableRoot = Split-Path -Parent $LaunchDir
$AppDir = Join-Path $PortableRoot "01_專案程式碼"
$DataDir = Join-Path $AppDir "data"
$ToolRoot = Join-Path $PortableRoot "03_虛擬機與部署工具"
$InstallDir = Join-Path $ToolRoot "安裝檔放這裡"
$VmBaseDir = Join-Path $ToolRoot "VM映像檔放這裡"
$VmName = "SmartWeatherHome-VM"
$VboxFile = Join-Path $VmBaseDir "$VmName\$VmName.vbox"
$OvaFile = Join-Path $InstallDir "ubuntu-22.04-server-amd64.ova"
$SeedIso = Join-Path $InstallDir "seed.iso"
$SshKey = Join-Path $InstallDir "vm_ssh_key"
$PortPyExe = Join-Path $InstallDir "python_portable\python.exe"
$PidFile = Join-Path $DataDir "runtime_pids.json"
$UrlTxt = Join-Path $LaunchDir "目前公開網址_點我複製.txt"
$VmWebPort = 8080
$VmLocalUrl = "http://127.0.0.1:$VmWebPort"

function Get-FreeTcpPort {
    param([int[]]$Candidates = @(8080, 8088, 18088))
    foreach ($p in $Candidates) {
        try {
            $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $p)
            $listener.Start()
            $listener.Stop()
            return $p
        } catch {}
    }
    return 18088
}

function Set-VmHypervisorCompat {
    param(
        [string]$VBoxExe,
        [string]$Name
    )
    $hvActive = $false
    try {
        if ((Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue).HypervisorPresent) {
            $hvActive = $true
        }
    } catch {}
    if (-not $hvActive) {
        try {
            $hvci = Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity" -ErrorAction SilentlyContinue
            if ($hvci -and $hvci.Enabled -eq 1) { $hvActive = $true }
        } catch {}
    }

    if ($hvActive) {
        Write-Host "      ↳ 偵測到 Windows 核心隔離／Hyper-V 啟用中，套用 VirtualBox NEM 穩定相容設定 (1 vCPU + Hyper-V)..." -ForegroundColor Yellow
        & $VBoxExe modifyvm "$Name" --cpus 1 --paravirtprovider hyperv --x2apic off --largepages off --hpet on 2>$null | Out-Null
        & $VBoxExe modifyvm "$Name" --apic on 2>$null | Out-Null
    } else {
        & $VBoxExe modifyvm "$Name" --cpus 2 --paravirtprovider default --apic on --x2apic on --largepages on --hpet off 2>$null | Out-Null
    }
}

New-Item -ItemType Directory -Force $DataDir, $InstallDir, $VmBaseDir | Out-Null

Write-Host "========================================================================" -ForegroundColor Cyan
Write-Host "  🐧 智慧生活與模擬家居 × AI & LINE — 全自動 Ubuntu 虛擬機一鍵啟動器" -ForegroundColor Cyan
Write-Host "  核心三大支柱：VirtualBox Ubuntu 虛擬機 ＋ 網頁與 API ＋ LINE 推播" -ForegroundColor Cyan
Write-Host "========================================================================" -ForegroundColor Cyan
Write-Host "隨身硬碟位置：$PortableRoot`n" -ForegroundColor Gray

# ------------------------------------------------------------------------
# [1/5] Auto-detect & Auto-install VirtualBox (Mandatory VM pillar!)
# ------------------------------------------------------------------------
function Find-VBoxManage {
    $candidates = [System.Collections.Generic.List[string]]::new()

    # 1. Check Windows Registry (works for ANY custom install drive/folder, even immediately after installing!)
    foreach ($regPath in @(
        "HKLM:\SOFTWARE\Oracle\VirtualBox",
        "HKLM:\SOFTWARE\WOW6432Node\Oracle\VirtualBox"
    )) {
        try {
            $dir = (Get-ItemProperty -Path $regPath -ErrorAction SilentlyContinue).InstallDir
            if ($dir) { $candidates.Add((Join-Path $dir "VBoxManage.exe")) }
        } catch {}
    }

    # 2. Check Machine/Process environment variables set by VirtualBox installer
    foreach ($envName in @("VBOX_MSI_INSTALL_PATH", "VBOX_INSTALL_PATH")) {
        foreach ($scope in @("Process", "Machine", "User")) {
            $dir = [Environment]::GetEnvironmentVariable($envName, $scope)
            if ($dir) { $candidates.Add((Join-Path $dir "VBoxManage.exe")) }
        }
    }

    # 3. Check standard & common custom install folders across local drives
    $candidates.Add("C:\Program Files\Oracle\VirtualBox\VBoxManage.exe")
    if ($env:ProgramFiles) {
        $candidates.Add((Join-Path $env:ProgramFiles "Oracle\VirtualBox\VBoxManage.exe"))
    }
    foreach ($drv in (Get-PSDrive -PSProvider FileSystem -ErrorAction SilentlyContinue | Where-Object { $_.Root -match "^[A-Z]:\\$" })) {
        $candidates.Add((Join-Path $drv.Root "VirtualBox\VBoxManage.exe"))
        $candidates.Add((Join-Path $drv.Root "Oracle\VirtualBox\VBoxManage.exe"))
        $candidates.Add((Join-Path $drv.Root "Program Files\Oracle\VirtualBox\VBoxManage.exe"))
    }

    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) { return $c }
    }
    $cmd = Get-Command VBoxManage -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

Write-Host "[1/5] 檢查 VirtualBox 虛擬機環境..." -ForegroundColor Yellow
$VBoxManage = Find-VBoxManage
if (-not $VBoxManage) {
    Write-Host "      ↳ 偵測到此電腦尚未安裝 VirtualBox，正在準備自動安裝..." -ForegroundColor Yellow
    $installer = Get-ChildItem $InstallDir -Filter "VirtualBox-*-Win.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $installer) {
        Write-Host "      ↳ 隨身碟未找到安裝檔，正在從 Oracle 官方自動下載 VirtualBox..." -ForegroundColor Yellow
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $dlPath = Join-Path $InstallDir "VirtualBox-7.2.22-175245-Win.exe"
        Invoke-WebRequest -Uri "https://download.virtualbox.org/virtualbox/7.2.22/VirtualBox-7.2.22-175245-Win.exe" -OutFile $dlPath -UseBasicParsing
        $installer = Get-Item $dlPath
    }
    Write-Host "      ↳ 正在啟動安裝程式：$($installer.Name)" -ForegroundColor Green
    Write-Host "      ★ 請在彈出視窗點選「是 (UAC) → 下一步到底 → 完成」，裝完本腳本會自動繼續！" -ForegroundColor Cyan
    Start-Process -FilePath $installer.FullName -Wait
    $VBoxManage = Find-VBoxManage
    if (-not $VBoxManage) {
        Write-Host "[提示] VirtualBox 尚未完成安裝（或需重開機）。請裝完後再雙擊一次本檔案即可！" -ForegroundColor Red
        exit 1
    }
}
Write-Host "      ✅ VirtualBox 已就緒：$VBoxManage" -ForegroundColor Green

# ------------------------------------------------------------------------
# [2/5] Ensure SmartWeatherHome-VM exists on portable drive (auto-import OVA if first time)
# ------------------------------------------------------------------------
Write-Host "[2/5] 檢查 Ubuntu 22.04 Server 虛擬機 ($VmName)..." -ForegroundColor Yellow
$bridgedIf = $null
$curIfName = $null
foreach ($line in (& $VBoxManage list bridgedifs 2>$null)) {
    if ($line -match '^Name:\s+(.+)$') {
        $curIfName = $Matches[1].Trim()
        if (-not $bridgedIf) { $bridgedIf = $curIfName }
    } elseif ($line -match '^Status:\s+Up' -and $curIfName) {
        $bridgedIf = $curIfName
        break
    }
}
$isFirstBoot = $false

if (Test-Path $VboxFile) {
    $existing = & $VBoxManage list vms | Select-String "`"$VmName`""
    if (-not $existing) {
        Write-Host "      ↳ 偵測到新電腦，正在自動掛載隨身硬碟裡的既有虛擬機..." -ForegroundColor Yellow
        & $VBoxManage registervm "$VboxFile"
    }
    $runningNow = & $VBoxManage list runningvms | Select-String "`"$VmName`""
    if ($runningNow) {
        $vmInfoNow = & $VBoxManage showvminfo "$VmName" --machinereadable 2>$null
        $pfMatch = ($vmInfoNow | Select-String 'Forwarding\(\d+\)="web_http,tcp,[^,]*,(\d+),')
        if ($pfMatch) {
            $VmWebPort = [int]$pfMatch.Matches[0].Groups[1].Value
        }
    } else {
        $VmWebPort = Get-FreeTcpPort -Candidates @(8080, 8088, 18088)
        & $VBoxManage modifyvm "$VmName" --natpf1 delete "web_http" 2>$null
        & $VBoxManage modifyvm "$VmName" --natpf1 "web_http,tcp,127.0.0.1,$VmWebPort,,80" 2>$null
        if ($bridgedIf) {
            & $VBoxManage modifyvm "$VmName" --nic2 bridged --bridgeadapter2 "$bridgedIf" 2>$null
        }
        if (Test-Path $SeedIso) {
            $vmInfoPre = (& $VBoxManage showvminfo "$VmName" --machinereadable 2>$null) -join "`n"
            $ctlName = "IDE"
            if ($vmInfoPre -match 'storagecontrollername0="([^"]+)"') { $ctlName = $Matches[1] }
            & $VBoxManage storageattach "$VmName" --storagectl "$ctlName" --port 1 --device 0 --type dvddrive --medium "$SeedIso" 2>$null
        }
        Set-VmHypervisorCompat -VBoxExe $VBoxManage -Name $VmName
    }
    $VmLocalUrl = "http://127.0.0.1:$VmWebPort"
    Write-Host "      ✅ 已找到隨身硬碟裡的 Ubuntu 虛擬機！（本機埠號：$VmWebPort -> VM:80）" -ForegroundColor Green
} else {
    $isFirstBoot = $true
    $VmWebPort = Get-FreeTcpPort -Candidates @(8080, 8088, 18088)
    $VmLocalUrl = "http://127.0.0.1:$VmWebPort"
    if (-not (Test-Path $OvaFile)) {
        Write-Host "      ↳ 正在從 Ubuntu 官方下載 22.04 Server 映像檔 (約 660 MB)..." -ForegroundColor Yellow
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri "https://cloud-images.ubuntu.com/jammy/current/jammy-server-cloudimg-amd64.ova" -OutFile $OvaFile -UseBasicParsing
    }
    Write-Host "      ↳ 首次建機：正在將 Ubuntu 22.04 OVA 解壓匯入至隨身硬碟（約 1 分鐘）..." -ForegroundColor Yellow
    & $VBoxManage import "$OvaFile" `
        --vsys 0 `
        --vmname "$VmName" `
        --basefolder "$VmBaseDir" `
        --cpus 2 `
        --memory 2048
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[錯誤] Ubuntu OVA 匯入失敗，請確認磁碟空間至少剩餘 5 GB 並確認 BIOS 已開啟虛擬化 (VT-x/SVM)。" -ForegroundColor Red
        exit 1
    }

    Write-Host "      ↳ 設定雙網卡 (NAT 轉發 $VmWebPort->80、2222->22 ＋ 橋接區網)..." -ForegroundColor Yellow
    & $VBoxManage modifyvm "$VmName" --nic1 nat
    & $VBoxManage modifyvm "$VmName" --natpf1 "web_http,tcp,127.0.0.1,$VmWebPort,,80" 2>$null
    & $VBoxManage modifyvm "$VmName" --natpf1 "ssh_port,tcp,127.0.0.1,2222,,22" 2>$null
    if ($bridgedIf) {
        & $VBoxManage modifyvm "$VmName" --nic2 bridged --bridgeadapter2 "$bridgedIf"
    }

    if (Test-Path $SeedIso) {
        Write-Host "      ↳ 掛載自動裝機光碟 seed.iso（首次開機自動安裝 nginx / Flask / ffmpeg / cloudflared）..." -ForegroundColor Yellow
        $vmInfo = (& $VBoxManage showvminfo "$VmName" --machinereadable) -join "`n"
        $ctlName = "IDE"
        if ($vmInfo -match 'storagecontrollername0="([^"]+)"') { $ctlName = $Matches[1] }
        & $VBoxManage storageattach "$VmName" --storagectl "$ctlName" --port 1 --device 0 --type dvddrive --medium "$SeedIso" 2>$null
        if ($LASTEXITCODE -ne 0) {
            & $VBoxManage storagectl "$VmName" --name "CloudInitIDE" --add ide 2>$null
            & $VBoxManage storageattach "$VmName" --storagectl "CloudInitIDE" --port 0 --device 0 --type dvddrive --medium "$SeedIso"
        }
    }
    Set-VmHypervisorCompat -VBoxExe $VBoxManage -Name $VmName
    Write-Host "      ✅ Ubuntu 22.04 Server 虛擬機已建立完成！" -ForegroundColor Green
}

# ------------------------------------------------------------------------
# [3/5] Boot Ubuntu VM + Start lightweight Windows Anti-Sleep keeper
# ------------------------------------------------------------------------
Write-Host "[3/5] 啟動 Ubuntu 虛擬機並開啟主機防休眠保護..." -ForegroundColor Yellow
$runningNow = & $VBoxManage list runningvms | Select-String "`"$VmName`""
if (-not $runningNow) {
    & $VBoxManage startvm "$VmName" --type gui
    if ($LASTEXITCODE -ne 0) {
        Start-Sleep -Seconds 3
        & $VBoxManage startvm "$VmName" --type gui
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[錯誤] 虛擬機啟動失敗，請檢查 VirtualBox 錯誤訊息。" -ForegroundColor Red
        exit 1
    }
    Write-Host "      ✅ 已開啟 VirtualBox 虛擬機視窗（登入帳號／密碼：simon / simon）！" -ForegroundColor Green
} else {
    Write-Host "      ✅ Ubuntu 虛擬機已在背景運作中！" -ForegroundColor Green
}

# Start anti-sleep keeper (stops cleanly via stop_all.ps1)
$keepAwakePid = $null
if (Test-Path $PidFile) {
    try {
        $old = Get-Content $PidFile -Raw | ConvertFrom-Json
        if ($old.keep_awake_pid) { Stop-Process -Id $old.keep_awake_pid -Force -ErrorAction SilentlyContinue }
    } catch {}
}
$pyForAwake = if (Test-Path $PortPyExe) { $PortPyExe } else { (Get-Command python -ErrorAction SilentlyContinue).Source }
if ($pyForAwake -and (Test-Path (Join-Path $AppDir "keep_awake.py"))) {
    $kaProc = Start-Process -FilePath $pyForAwake `
        -ArgumentList (Join-Path $AppDir "keep_awake.py") `
        -WorkingDirectory $AppDir `
        -WindowStyle Hidden `
        -PassThru
    $keepAwakePid = $kaProc.Id
    Write-Host "      ✅ 已啟用 Windows 防自動休眠保護（螢幕可關省電，虛擬機不斷線）！" -ForegroundColor Green
}

# ------------------------------------------------------------------------
# [4/5] Wait for Ubuntu VM nginx + Flask /health + auto-sync latest code via SSH
# ------------------------------------------------------------------------
if ($isFirstBoot) {
    Write-Host "[4/5] 首次開機自動裝機中（Ubuntu 正在安裝 nginx / Python / ffmpeg / cloudflared，約需 2～4 分鐘）..." -ForegroundColor Yellow
} else {
    Write-Host "[4/5] 等待 Ubuntu 虛擬機開機與網站服務就緒（約 20～40 秒）..." -ForegroundColor Yellow
}

$vmReady = $false
$maxWait = if ($isFirstBoot) { 210 } else { 60 }
for ($i = 1; $i -le $maxWait; $i++) {
    try {
        $h = Invoke-RestMethod -Uri "$VmLocalUrl/health" -TimeoutSec 2
        if ($h.status -eq "ok") {
            $vmReady = $true
            break
        }
    } catch {}
    if (($i % 10) -eq 0) {
        Write-Host "      ⏳ 等待 Ubuntu VM 網站啟動中... ($($i * 2) 秒)" -ForegroundColor Gray
    }
    Start-Sleep -Seconds 2
}

if (-not $vmReady) {
    Write-Host "`n⚠️ 等待 Ubuntu VM 網站回應逾時。" -ForegroundColor Yellow
    Write-Host "   如果是第一次建機、網速較慢，VM 可能還在安裝套件；請在 VirtualBox 視窗登入 simon / simon 執行：" -ForegroundColor Yellow
    Write-Host "   tail -f /var/log/cloud-init-output.log" -ForegroundColor Cyan
    exit 1
}
Write-Host "      ✅ Ubuntu 虛擬機網站與 API 已啟動 ($VmLocalUrl)！" -ForegroundColor Green

# Auto-sync latest code from portable drive into VM (never overwrites VM's data/app.db!)
$vmLanIp = ""
$sshExe = (Get-Command ssh -ErrorAction SilentlyContinue).Source
$scpExe = (Get-Command scp -ErrorAction SilentlyContinue).Source
$tmpKey = $null
if ($sshExe -and (Test-Path $SshKey)) {
    # Copy SSH key to NTFS %TEMP% with strict owner-only ACL (exFAT has no ACLs, which OpenSSH rejects)
    $me = (whoami).Trim()
    $staleOld = Join-Path $env:TEMP "smart_vm_ssh_key"
    if (Test-Path $staleOld) {
        & icacls $staleOld /grant "${me}:F" 2>$null | Out-Null
        Remove-Item -Force $staleOld -ErrorAction SilentlyContinue
    }
    $tmpKey = Join-Path $env:TEMP "smart_vm_ssh_key_$PID"
    if (Test-Path $tmpKey) {
        & icacls $tmpKey /grant "${me}:F" 2>$null | Out-Null
        Remove-Item -Force $tmpKey -ErrorAction SilentlyContinue
    }
    Copy-Item $SshKey $tmpKey -Force
    & icacls $tmpKey /reset 2>$null | Out-Null
    & icacls $tmpKey /inheritance:r 2>$null | Out-Null
    & icacls $tmpKey /grant:r "${me}:F" 2>$null | Out-Null
}

if (-not $isFirstBoot -and $sshExe -and $scpExe -and $tmpKey) {
    Write-Host "      ↳ 正在同步隨身硬碟最新程式碼至 Ubuntu 虛擬機（保留 VM 資料庫）..." -ForegroundColor Yellow
    try {
        $sshArgs = @("-i", $tmpKey, "-p", "2222", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=NUL", "-o", "ConnectTimeout=5", "-o", "BatchMode=yes")
        $scpArgs = @("-i", $tmpKey, "-P", "2222", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=NUL", "-o", "ConnectTimeout=5", "-o", "BatchMode=yes")
        $testOk = & $sshExe @sshArgs ubuntu@127.0.0.1 "echo OK" 2>$null
        if ($testOk -match "OK") {
            foreach ($f in @("app.py", "config.py", "db.py", "requirements.txt", ".env")) {
                $src = Join-Path $AppDir $f
                if (Test-Path $src) { & $scpExe @scpArgs $src "ubuntu@127.0.0.1:/opt/smart-weather-home/$f" 2>$null | Out-Null }
            }
            & $scpExe @scpArgs -r (Join-Path $AppDir "services") (Join-Path $AppDir "templates") (Join-Path $AppDir "static") "ubuntu@127.0.0.1:/opt/smart-weather-home/" 2>$null | Out-Null
            $vmTunnelLocal = Join-Path $ToolRoot "vm_deploy\vm_tunnel.sh"
            if (Test-Path $vmTunnelLocal) {
                & $scpExe @scpArgs $vmTunnelLocal "ubuntu@127.0.0.1:/opt/smart-weather-home/vm_deploy/vm_tunnel.sh" 2>$null | Out-Null
                & $sshExe @sshArgs ubuntu@127.0.0.1 "chmod +x /opt/smart-weather-home/vm_deploy/vm_tunnel.sh" 2>$null | Out-Null
            }
            & $sshExe @sshArgs ubuntu@127.0.0.1 "sudo systemctl restart smart-home-web.service" 2>$null | Out-Null
            Start-Sleep -Seconds 2
            Write-Host "      ✅ 已同步最新程式碼至 Ubuntu 虛擬機並重載完成！" -ForegroundColor Green
        }
    } catch {}
}

if ($sshExe -and $tmpKey) {
    try {
        $ips = (& $sshExe -i $tmpKey -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=NUL -o ConnectTimeout=4 -o BatchMode=yes ubuntu@127.0.0.1 "hostname -I" 2>$null)
        if ($ips) {
            $vmLanIp = ($ips -split "\s+" | Where-Object { $_ -match "^\d+\.\d+\.\d+\.\d+$" -and $_ -notlike "10.0.2.*" } | Select-Object -First 1)
        }
    } catch {}
    Remove-Item -Force $tmpKey -ErrorAction SilentlyContinue
}

# ------------------------------------------------------------------------
# [5/5] Wait for Ubuntu VM's built-in Cloudflare Tunnel & LINE Webhook sync
# ------------------------------------------------------------------------
Write-Host "[5/5] 正在讀取 Ubuntu 虛擬機內的 Cloudflare HTTPS 網址與 LINE Webhook 狀態..." -ForegroundColor Yellow
$health = $null
$publicUrl = ""
for ($i = 1; $i -le 30; $i++) {
    try {
        $health = Invoke-RestMethod -Uri "$VmLocalUrl/health" -TimeoutSec 3
        if ($health.public_web_url -and $health.public_web_url.StartsWith("https://")) {
            $publicUrl = $health.public_web_url
            if ($health.webhook_synced) { break }
        }
    } catch {}
    Start-Sleep -Seconds 2
}

@{
    mode           = "ubuntu_vm"
    vm_name        = $VmName
    web_port       = $VmWebPort
    keep_awake_pid = $keepAwakePid
    local_url      = $VmLocalUrl
    vm_lan_ip      = $vmLanIp
    public_url     = $publicUrl
} | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

$webhookNote = if ($health -and $health.webhook_synced -and $health.webhook_active) {
    "✅ LINE Webhook 已由 Ubuntu 虛擬機自動更新並啟用！"
} elseif ($health -and $health.webhook_detail) {
    "ℹ️ LINE Webhook 狀態：$($health.webhook_detail)"
} else {
    "⏳ LINE Webhook 同步中（稍等 10 秒即可用手機 LINE 測試）"
}

$lanLine = if ($vmLanIp) { "http://$vmLanIp" } else { "請在 VM 視窗輸入 hostname -I 查看" }
$urlSummary = @"
========================================================================
  🐧 目前運作模式：VirtualBox Ubuntu 22.04 Server 虛擬機 ($VmName)
  三大核心：Ubuntu 虛擬機 ＋ 網頁與 API ＋ LINE 推播（全部上線中！）
========================================================================

1. 手機／外部公開網頁（由 Ubuntu VM 內 cloudflared 產生）：
   $publicUrl

2. LINE Webhook URL（Ubuntu VM 已自動同步至 LINE 後台）：
   $publicUrl/callback

3. Wokwi ESP32 sketch.ino -> SERVER_URL：
   $publicUrl/api/home/status

4. 本機瀏覽器連進 Ubuntu VM：
   $VmLocalUrl

5. 教室區網直連 Ubuntu VM（網卡2橋接）：
   $lanLine
========================================================================
"@
[System.IO.File]::WriteAllText($UrlTxt, $urlSummary, (New-Object System.Text.UTF8Encoding($true)))

Write-Host "`n========================================================================" -ForegroundColor Green
Write-Host "  🎉 全部啟動成功！（Ubuntu 虛擬機 ＋ 網頁與 API ＋ LINE 推播）" -ForegroundColor Green
Write-Host "========================================================================" -ForegroundColor Green
Write-Host "  🐧 執行環境  ：$($health.runtime_env) ($($health.hostname))" -ForegroundColor Cyan
Write-Host "  🌐 本機連 VM ：$VmLocalUrl"
Write-Host "  🏫 區網 VM IP：$lanLine"
Write-Host "  📱 手機公開網：$publicUrl" -ForegroundColor Cyan
Write-Host "  💬 LINE 狀態 ：$webhookNote" -ForegroundColor Magenta
Write-Host "========================================================================" -ForegroundColor Green
Write-Host "  ※ 關閉電腦或拔除隨身硬碟前，請點「02_一鍵停止所有背景服務.bat」安全關機 Ubuntu VM！`n" -ForegroundColor Gray

if (-not $NoBrowser) {
    Start-Process $VmLocalUrl
}
