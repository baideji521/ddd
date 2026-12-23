# TRAE CN 自动签到 · Windows 一键安装
#
# 创建两个计划任务（对齐 WorkBuddy v18 的 WorkBuddyAutoSignin / WorkBuddyGrowthPoll）：
#   1) TraeCNSignin   每天 09:10                    签到（静默写日志）
#   2) TraeCNPoll     每天 1/5/9/13/17/21 点        补签（未签才签）
#
# 零窗口、不占 Token、开机错过会自动补跑（StartWhenAvailable）。
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File .\install-windows.ps1
#   或双击 安装计划任务.cmd（会自动申请管理员权限）

$ErrorActionPreference = "Stop"

# ---- 自动提权 ----
$ident = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal0 = New-Object Security.Principal.WindowsPrincipal($ident)
if (-not $principal0.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host "需要管理员权限注册计划任务，正在申请…" -ForegroundColor Yellow
    try {
        Start-Process powershell.exe -Verb RunAs -ArgumentList @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $PSCommandPath + '"')
        ) | Out-Null
    } catch {
        Write-Host "提权被拒绝。请右键 安装计划任务.cmd → 以管理员身份运行。" -ForegroundColor Red
    }
    exit
}

# ====== 一般不用改；自动探测失败时手填 ======
$ManualPythonw = ""
$ManualSignin  = ""
# ============================================

function Find-Pythonw {
    $c = (Get-Command pythonw -ErrorAction SilentlyContinue).Source
    if ($c -and (Test-Path -LiteralPath $c)) { return $c }

    $py = (Get-Command python -ErrorAction SilentlyContinue).Source
    if ($py) {
        $c = Join-Path (Split-Path $py) "pythonw.exe"
        if (Test-Path -LiteralPath $c) { return $c }
    }

    foreach ($pat in @(
        "C:\Python3*\pythonw.exe",
        "$env:LOCALAPPDATA\Programs\Python\Python3*\pythonw.exe",
        "C:\Program Files\Python3*\pythonw.exe"
    )) {
        $hit = Get-ChildItem $pat -ErrorAction SilentlyContinue |
               Sort-Object FullName -Descending | Select-Object -First 1
        if ($hit) { return $hit.FullName }
    }

    $launcher = Join-Path $env:SystemRoot "py.exe"
    if (Test-Path -LiteralPath $launcher) {
        try {
            $exe = (& $launcher -3 -c "import sys;print(sys.executable)" 2>$null | Select-Object -Last 1)
            if ($exe) {
                $c = Join-Path (Split-Path $exe.Trim()) "pythonw.exe"
                if (Test-Path -LiteralPath $c) { return $c }
            }
        } catch { }
    }
    return $null
}

Write-Host ""
Write-Host "TRAE CN 自动签到 · 一键安装" -ForegroundColor Cyan
Write-Host ("-" * 46) -ForegroundColor DarkGray

# --- 1. pythonw ---
Write-Host "[1/3] 定位 pythonw.exe ..." -NoNewline
$pythonw = $ManualPythonw
if (-not $pythonw -or -not (Test-Path -LiteralPath $pythonw)) { $pythonw = Find-Pythonw }
if (-not $pythonw -or -not (Test-Path -LiteralPath $pythonw)) {
    Write-Host " 失败" -ForegroundColor Red
    Write-Host "没找到 pythonw.exe。先装 Python 3：https://www.python.org/downloads/" -ForegroundColor Yellow
    exit 1
}
Write-Host " $pythonw" -ForegroundColor Green

# --- 2. signin.py ---
Write-Host "[2/3] 定位 trae_signin.py ..." -NoNewline
$signin = $ManualSignin
if (-not $signin -or -not (Test-Path -LiteralPath $signin)) {
    if ($PSScriptRoot) { $signin = Join-Path $PSScriptRoot "trae_signin.py" }
}
if (-not $signin -or -not (Test-Path -LiteralPath $signin)) {
    Write-Host " 失败" -ForegroundColor Red
    Write-Host "本脚本要和 trae_signin.py 放在同一目录（_internal）。" -ForegroundColor Yellow
    exit 1
}
$signin = (Resolve-Path -LiteralPath $signin).Path
Write-Host " $signin" -ForegroundColor Green

# --- 3. 计划任务 ---
Write-Host "[3/3] 创建计划任务 ..." -NoNewline
$userId = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
if (-not $userId) { $userId = "$env:USERDOMAIN\$env:USERNAME" }
$taskPrincipal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited

$created = @()
try {
    $act1 = New-ScheduledTaskAction -Execute $pythonw -Argument ('"' + $signin + '" silent')
    $tri1 = New-ScheduledTaskTrigger -Daily -At "09:10"
    $set1 = New-ScheduledTaskSettingsSet -StartWhenAvailable -Hidden `
            -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries `
            -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
    Register-ScheduledTask -TaskName "TraeCNSignin" -TaskPath "\" `
        -Action $act1 -Trigger $tri1 -Settings $set1 -Principal $taskPrincipal `
        -Description "TRAE CN daily auto signin (silent)" -Force | Out-Null
    $created += "TraeCNSignin"

    $tri2 = @()
    foreach ($hh in @("01:00", "05:00", "09:00", "13:00", "17:00", "21:00")) {
        $tri2 += New-ScheduledTaskTrigger -Daily -At $hh
    }
    $act2 = New-ScheduledTaskAction -Execute $pythonw -Argument ('"' + $signin + '" silent-poll')
    $set2 = New-ScheduledTaskSettingsSet -StartWhenAvailable -Hidden `
            -DontStopIfGoingOnBatteries -AllowStartIfOnBatteries `
            -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
    Register-ScheduledTask -TaskName "TraeCNPoll" -TaskPath "\" `
        -Action $act2 -Trigger $tri2 -Settings $set2 -Principal $taskPrincipal `
        -Description "TRAE CN poll (catch-up signin)" -Force | Out-Null
    $created += "TraeCNPoll"
} catch {
    Write-Host " 失败" -ForegroundColor Red
    Write-Host ("错误：" + $_.Exception.Message) -ForegroundColor Red
    Write-Host "若提示 0x80070005，请右键 安装计划任务.cmd → 以管理员身份运行。" -ForegroundColor Yellow
    exit 1
}
Write-Host " 完成" -ForegroundColor Green

Write-Host ""
Write-Host "两个定时任务已就位：" -ForegroundColor Green
foreach ($n in $created) {
    $t = Get-ScheduledTask -TaskName $n -TaskPath "\"
    $i = Get-ScheduledTaskInfo -TaskName $n -TaskPath "\"
    Write-Host ("  {0,-14} {1,-8} 下次运行 {2}" -f $n, $t.State, $i.NextRunTime)
}

$root = Split-Path -Path (Split-Path -Path $signin -Parent) -Parent
Write-Host ""
Write-Host ("日志：" + (Join-Path $root "logs\signin.log")) -ForegroundColor Cyan
Write-Host "卸载：" -ForegroundColor DarkGray
Write-Host '  Unregister-ScheduledTask -TaskName "TraeCNSignin" -Confirm:$false' -ForegroundColor DarkGray
Write-Host '  Unregister-ScheduledTask -TaskName "TraeCNPoll" -Confirm:$false' -ForegroundColor DarkGray
