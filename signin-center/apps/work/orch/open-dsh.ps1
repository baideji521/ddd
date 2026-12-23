# One-click launcher for DSH NEXT: ensure the WorkBuddy relay is up, then start the app.
# Called hidden by open-dsh.vbs
$ErrorActionPreference = 'Continue'

$RelayDir  = $PSScriptRoot
$Python    = 'C:\Program Files\Python312\python.exe'
$Port      = 8460
$HealthUrl = "http://127.0.0.1:$Port/healthz"
$DshExe    = 'D:\DSHNEXT\DSH NEXT\DSH NEXT.exe'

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

if (-not (Test-Relay)) {
    if (Test-Port) {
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

    for ($i = 0; $i -lt 90; $i++) {
        Start-Sleep -Seconds 1
        if (Test-Relay) { break }
    }
}

if (Test-Path $DshExe) {
    Start-Process -FilePath $DshExe -WorkingDirectory (Split-Path $DshExe) | Out-Null
} else {
    Start-Process -FilePath $DshExe -ErrorAction SilentlyContinue | Out-Null
}
