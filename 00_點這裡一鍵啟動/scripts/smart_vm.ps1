$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
chcp 65001 | Out-Null

$LaunchDir = Split-Path -Parent $PSScriptRoot
$PortableRoot = Split-Path -Parent $LaunchDir
$ToolRoot = Join-Path $PortableRoot "03_虛擬機與部署工具"
$InstallDir = Join-Path $ToolRoot "安裝檔放這裡"
$VmBaseDir = Join-Path $ToolRoot "VM映像檔放這裡"
$VmName = "SmartWeatherHome-VM"
$VboxFile = Join-Path $VmBaseDir "$VmName\$VmName.vbox"
$OvaFile = Join-Path $InstallDir "ubuntu-22.04-server-amd64.ova"
$SeedIso = Join-Path $InstallDir "seed.iso"

Write-Host "================================================================" -ForegroundColor Cyan
Write-Host "  Ubuntu 22.04 Linux 虛擬機 — 智慧一鍵建置與跨電腦啟動器" -ForegroundColor Cyan
Write-Host "================================================================`n" -ForegroundColor Cyan

$VBoxManage = "C:\Program Files\Oracle\VirtualBox\VBoxManage.exe"
if (-not (Test-Path $VBoxManage)) {
    $cmd = Get-Command VBoxManage -ErrorAction SilentlyContinue
    if ($cmd) { $VBoxManage = $cmd.Source }
}

if (-not (Test-Path $VBoxManage)) {
    Write-Host "[偵測結果] 這台電腦尚未安裝 VirtualBox！" -ForegroundColor Yellow
    $installer = Get-ChildItem $InstallDir -Filter "VirtualBox-*-Win.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($installer) {
        Write-Host "正在開啟隨身硬碟裡的安裝檔：$($installer.Name)" -ForegroundColor Green
        Write-Host "請點選「是 (UAC) → 下一步到底 → 完成」，裝好後再雙擊一次本檔案即可！`n" -ForegroundColor Cyan
        Start-Process -FilePath $installer.FullName -Wait
    } else {
        Write-Host "[錯誤] 找不到 VirtualBox 安裝檔：$InstallDir" -ForegroundColor Red
    }
    exit 0
}

# Case A: VM already exists on the portable drive -> register (if new PC) & launch!
if (Test-Path $VboxFile) {
    $existing = & $VBoxManage list vms | Select-String "`"$VmName`""
    if (-not $existing) {
        Write-Host "[偵測到新電腦] 正在掛載隨身硬碟裡的虛擬機：$VboxFile" -ForegroundColor Yellow
        & $VBoxManage registervm "$VboxFile"
    }
    $bridgedIf = (& $VBoxManage list bridgedifs | Select-String "^Name:\s+(.+)$" | ForEach-Object { $_.Matches[0].Groups[1].Value.Trim() } | Select-Object -First 1)
    if ($bridgedIf) {
        & $VBoxManage modifyvm "$VmName" --bridgeadapter2 "$bridgedIf" 2>$null
    }
    Write-Host "✅ 正在啟動隨身硬碟裡的 Ubuntu 虛擬機 ($VmName)！" -ForegroundColor Green
    Write-Host "   • 帳號/密碼：ubuntu / ubuntu"
    Write-Host "   • 開機後瀏覽器開：http://127.0.0.1:18088 （或 VM 區網 IP）"
    & $VBoxManage startvm "$VmName" --type gui
    exit 0
}

# Case B: First time -> import official Ubuntu 22.04 OVA into portable drive + attach auto-setup seed.iso
if (-not (Test-Path $OvaFile)) {
    Write-Host "[錯誤] 找不到 Ubuntu 映像檔：$OvaFile" -ForegroundColor Red
    exit 1
}

Write-Host "[1/4] 首次建機：正在將 Ubuntu 22.04 匯入至隨身硬碟 ($VmBaseDir)..." -ForegroundColor Yellow
& $VBoxManage import "$OvaFile" `
    --vsys 0 `
    --vmname "$VmName" `
    --basefolder "$VmBaseDir" `
    --cpus 2 `
    --memory 2048

if ($LASTEXITCODE -ne 0) {
    Write-Host "[錯誤] 匯入失敗，請確認 VirtualBox 已正確安裝。" -ForegroundColor Red
    exit 1
}

Write-Host "[2/4] 設定雙網卡 (NAT + 橋接) 與 Port Forwarding (18088->80, 2222->22)..." -ForegroundColor Yellow
& $VBoxManage modifyvm "$VmName" --nic1 nat
& $VBoxManage modifyvm "$VmName" --natpf1 "web_http,tcp,127.0.0.1,18088,,80" 2>$null
& $VBoxManage modifyvm "$VmName" --natpf1 "ssh_port,tcp,127.0.0.1,2222,,22" 2>$null

$bridgedIf = (& $VBoxManage list bridgedifs | Select-String "^Name:\s+(.+)$" | ForEach-Object { $_.Matches[0].Groups[1].Value.Trim() } | Select-Object -First 1)
if ($bridgedIf) {
    & $VBoxManage modifyvm "$VmName" --nic2 bridged --bridgeadapter2 "$bridgedIf"
}

Write-Host "[3/4] 掛載自動裝機光碟 seed.iso（首次開機自動安裝全套專題程式與 .env）..." -ForegroundColor Yellow
if (Test-Path $SeedIso) {
    $vmInfo = & $VBoxManage showvminfo "$VmName" --machinereadable
    $ctlName = "IDE"
    if ($vmInfo -match 'storagecontrollername0="([^"]+)"') { $ctlName = $Matches[1] }
    & $VBoxManage storageattach "$VmName" --storagectl "$ctlName" --port 1 --device 0 --type dvddrive --medium "$SeedIso" 2>$null
    if ($LASTEXITCODE -ne 0) {
        & $VBoxManage storagectl "$VmName" --name "CloudInitIDE" --add ide 2>$null
        & $VBoxManage storageattach "$VmName" --storagectl "CloudInitIDE" --port 0 --device 0 --type dvddrive --medium "$SeedIso"
    }
}

Write-Host "`n[4/4] 啟動 Ubuntu 22.04 虛擬機！" -ForegroundColor Green
Write-Host "================================================================" -ForegroundColor Green
Write-Host "  • 預設登入帳號：ubuntu  ／  密碼：ubuntu"
Write-Host "  • 首次開機約 2～4 分鐘自動裝完 Flask / nginx / cloudflared / 專題程式碼"
Write-Host "  • 裝完後瀏覽器打開：http://127.0.0.1:18088 （或 VM 區網 IP）"
Write-Host "  • 進 VM 取得免費公開 HTTPS 網址："
Write-Host "    cloudflared tunnel --protocol http2 --url http://127.0.0.1:80"
Write-Host "================================================================" -ForegroundColor Green
& $VBoxManage startvm "$VmName" --type gui
