# One-click launcher: make sure the WorkBuddy relay is up, then open OpenCode.
# Called hidden by open-opencode.vbs
$ErrorActionPreference = 'Continue'

$RelayDir    = $PSScriptRoot
$Python      = 'C:\Program Files\Python312\python.exe'
$Port        = 8460
$HealthUrl   = "http://127.0.0.1:$Port/healthz"
$OpenCodeExe = 'C:\Users\Administrator\AppData\Local\Programs\ai.opencode.desktop\OpenCode.exe'

function Test-Relay {
    try {
        $r = Invoke-WebRequest -Uri $HealthUrl -TimeoutSec 5 -UseBasicParsing
        return ($r.StatusCode -eq 200)
    } catch {
        return $false
    }
}

function Test-Port {
    try {
        $c = New-Object System.Net.Sockets.TcpClient
        $c.Connect('127.0.0.1', $Port)
        $c.Close()
        return $true
    } catch {
        return $false
    }
}

# 1) Start relay if it is not answering yet (detached, hidden).
if (-not (Test-Relay)) {
    if (Test-Port) {
        # Port is taken but healthz is not ready: give it up to 20s.
        for ($i = 0; $i -lt 20; $i++) {
            Start-Sleep -Seconds 1
            if (Test-Relay) { break }
        }
    } else {
        Start-Process -FilePath $Python `
            -ArgumentList 'relay.py', '--port', "$Port" `
            -WorkingDirectory $RelayDir `
            -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $RelayDir 'logs_relay.out') `
            -RedirectStandardError  (Join-Path $RelayDir 'logs_relay.err')
    }

    # 2) Wait for readiness (token prewarm + first decrypt), max 90s.
    for ($i = 0; $i -lt 90; $i++) {
        Start-Sleep -Seconds 1
        if (Test-Relay) { break }
    }
}

# 3) Launch the app and exit.
if (Test-Path $OpenCodeExe) {
    Start-Process -FilePath $OpenCodeExe `
        -WorkingDirectory (Split-Path $OpenCodeExe) | Out-Null
}
