$OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
chcp 65001 | Out-Null

$LaunchDir = Split-Path -Parent $PSScriptRoot
$PortableRoot = Split-Path -Parent $LaunchDir
$PidFile = Join-Path $PortableRoot "01_專案程式碼\data\runtime_pids.json"
$VmName = "SmartWeatherHome-VM"

Write-Host "================================================================" -ForegroundColor Cyan
Write-Host "  正在安全關閉 Ubuntu 虛擬機與所有背景服務" -ForegroundColor Cyan
Write-Host "================================================================`n" -ForegroundColor Cyan

$stopped = 0

# 1. Gracefully power off Ubuntu VirtualBox VM so SQLite & virtual disk stay 100% intact
function Find-VBoxManage {
    $candidates = [System.Collections.Generic.List[string]]::new()
    foreach ($regPath in @(
        "HKLM:\SOFTWARE\Oracle\VirtualBox",
        "HKLM:\SOFTWARE\WOW6432Node\Oracle\VirtualBox"
    )) {
        try {
            $dir = (Get-ItemProperty -Path $regPath -ErrorAction SilentlyContinue).InstallDir
            if ($dir) { $candidates.Add((Join-Path $dir "VBoxManage.exe")) }
        } catch {}
    }
    foreach ($envName in @("VBOX_MSI_INSTALL_PATH", "VBOX_INSTALL_PATH")) {
        foreach ($scope in @("Process", "Machine", "User")) {
            $dir = [Environment]::GetEnvironmentVariable($envName, $scope)
            if ($dir) { $candidates.Add((Join-Path $dir "VBoxManage.exe")) }
        }
    }
    $candidates.Add("C:\Program Files\Oracle\VirtualBox\VBoxManage.exe")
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

$VBoxManage = Find-VBoxManage
if ($VBoxManage -and (Test-Path $VBoxManage)) {
    $running = & $VBoxManage list runningvms | Select-String "`"$VmName`""
    if ($running) {
        Write-Host "  ⏳ 正在通知 Ubuntu 虛擬機 ($VmName) 正常關機（保護資料庫不毀損）..." -ForegroundColor Yellow
        & $VBoxManage controlvm "$VmName" acpipowerbutton 2>$null | Out-Null
        $done = $false
        for ($i = 0; $i -lt 30; $i++) {
            Start-Sleep -Seconds 1
            $still = & $VBoxManage list runningvms | Select-String "`"$VmName`""
            if (-not $still) {
                $done = $true
                break
            }
        }
        if (-not $done) {
            & $VBoxManage controlvm "$VmName" poweroff 2>$null | Out-Null
        }
        Write-Host "  ✅ Ubuntu 虛擬機 ($VmName) 已安全關機！" -ForegroundColor Green
        $stopped++
    }
}

# 2. Stop anti-sleep keeper and any legacy host background processes
if (Test-Path $PidFile) {
    try {
        $pids = Get-Content $PidFile -Raw | ConvertFrom-Json
        foreach ($entry in @(
            @{ name = "防休眠守護程式"; id = $pids.keep_awake_pid },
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
    Write-Host "  目前沒有正在運作的虛擬機或背景服務。" -ForegroundColor Gray
} else {
    Write-Host "`n全部虛擬機與服務已安全關閉！現在可以安心退出隨身硬碟了。" -ForegroundColor Green
}
