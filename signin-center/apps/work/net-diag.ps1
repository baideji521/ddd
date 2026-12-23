# WorkBuddy Sign-in Widget - Network Self-Check (no Python, no admin required)
# Usage:  powershell -NoProfile -ExecutionPolicy Bypass -File .\net-diag.ps1
# Output is printed and also saved to net-diag-<timestamp>.txt
# NOTE: keep this file ASCII-only; Chinese text is avoided on purpose so that
#       Windows PowerShell 5.1 never mis-parses it under a non-UTF8 code page.

$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }
$TARGET = "copilot.tencent.com"
$CN = "WorkBuddy sign-in / network self-check"

$script:Report = New-Object System.Collections.Generic.List[string]
function Add-Line([string]$Text = "") {
    $script:Report.Add($Text) | Out-Null
    Write-Host $Text
}
function Tcp-Test([string]$H, [int]$P, [int]$TimeoutMs = 6000) {
    try {
        $c = New-Object System.Net.Sockets.TcpClient
        $iar = $c.BeginConnect($H, $P, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne($TimeoutMs)
        if (-not $ok) { $c.Close(); return $false }
        $c.EndConnect($iar)
        $c.Close()
        return $true
    } catch { return $false }
}

Add-Line "========== $CN =========="
Add-Line ("Time      : " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss zzz"))
Add-Line ("TimeZone  : " + (Get-TimeZone).DisplayName)
Add-Line ("Machine   : " + $env:COMPUTERNAME + " / " + $env:USERNAME + " / " + $env:PROCESSOR_ARCHITECTURE)
Add-Line ("WinVer    : " + [System.Environment]::OSVersion.VersionString)
Add-Line ("PSVersion : " + $PSVersionTable.PSVersion.ToString())
Add-Line ("Target    : " + $TARGET)
Add-Line ""

# Optional NTP offset check (best effort, no admin needed for outbound udp probe)
Add-Line "---- 0. Clock skew ----"
try {
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $resp = Invoke-WebRequest -Uri "https://www.baidu.com/" -Method Head -TimeoutSec 8 -UseBasicParsing
    $sw.Stop()
    $srv = $resp.Headers["Date"]
    if ($srv) {
        $dt = [DateTime]::Parse($srv).ToUniversalTime()
        $local = (Get-Date).ToUniversalTime()
        $skew = [Math]::Round(($local - $dt).TotalSeconds)
        Add-Line ("Skew      : " + $skew + " s (server: " + $dt.ToString("yyyy-MM-dd HH:mm:ss") + "Z)")
        if ([Math]::Abs($skew) -gt 120) {
            Add-Line "!! Clock is off by more than 2 minutes. TLS handshakes WILL fail with certificate errors."
            Add-Line "   Fix: Settings > Time & Language > Date & Time > Sync now"
        }
    } else { Add-Line "Skew      : server Date header unavailable" }
} catch {
    Add-Line ("Skew      : probe failed -> " + $_.Exception.GetBaseException().Message)
}
Add-Line ""

# ---------- 1. DNS ----------
Add-Line "---- 1. DNS ----"
try {
    $rec = Resolve-DnsName -Name $TARGET -Type A -ErrorAction Stop
    $ips = @($rec | Where-Object { $_.IPAddress } | ForEach-Object { $_.IPAddress })
    if ($ips.Count -eq 0) { Add-Line "A record  : NONE (resolution failed)" }
    else { Add-Line ("A record  : " + ($ips -join ", ")) }
} catch {
    Add-Line ("A record  : FAILED -> " + $_.Exception.Message)
}
try {
    $rec6 = Resolve-DnsName -Name $TARGET -Type AAAA -ErrorAction Stop
    $ips6 = @($rec6 | Where-Object { $_.IPAddress } | ForEach-Object { $_.IPAddress })
    if ($ips6.Count -gt 0) { Add-Line ("AAAA      : " + ($ips6 -join ", ")) }
} catch { }

$hostsFile = Join-Path $env:SystemRoot "System32\drivers\etc\hosts"
try {
    $lines = Get-Content $hostsFile -ErrorAction Stop
    $hits = @($lines | Where-Object { $_ -match "tencent|workbuddy|copilot" -and $_ -notmatch "^\s*#" })
    if ($hits.Count -gt 0) {
        Add-Line "!! hosts file has entries for this domain:"
        foreach ($h in $hits) { Add-Line ("     " + $h) }
    } else { Add-Line "hosts     : clean" }
} catch { Add-Line ("hosts     : unreadable -> " + $_.Exception.Message) }
Add-Line ""

# ---------- 2. Proxy (checked BEFORE tcp, because a dead proxy breaks everything) ----------
Add-Line "---- 2. Proxy settings (most common cause of HTTP -1) ----"
$proxyVars = @{}
foreach ($k in @("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "no_proxy")) {
    $v = [Environment]::GetEnvironmentVariable($k)
    if ($v) {
        $proxyVars[$k] = $v
        Add-Line ("Env       : $k=" + $v)
    }
}
try {
    $reg = Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings" -ErrorAction Stop
    Add-Line ("IE proxy  : Enable=" + $reg.ProxyEnable + " Server=" + $reg.ProxyServer + " Pac=" + $reg.AutoConfigURL)
} catch { Add-Line "IE proxy  : unreadable" }
try {
    $w = (netsh winhttp show proxy) 2>&1 | Out-String
    Add-Line ("WinHTTP   : " + ($w -replace "\s+", " ").Trim())
} catch { }

$probe = $null
if ($proxyVars.ContainsKey("HTTPS_PROXY")) { $probe = $proxyVars["HTTPS_PROXY"] }
elseif ($proxyVars.ContainsKey("https_proxy")) { $probe = $proxyVars["https_proxy"] }
elseif ($reg -and $reg.ProxyEnable -eq 1 -and $reg.ProxyServer) { $probe = $reg.ProxyServer }
if ($probe) {
    $p = $probe -replace "^https?://", ""
    $p = ($p -split ";")[0]
    $ph = ($p -split ":")[0]
    $pp = 8080
    if ($p -match ":(\d+)$") { $pp = [int]$Matches[1] }
    $alive = Tcp-Test $ph $pp 5000
    if ($alive) { Add-Line ("ProxyPort : $ph`:$pp ALIVE") }
    else {
        Add-Line ("!! ProxyPort : $ph`:$pp DEAD - proxy is configured but nothing is listening")
        Add-Line "   This alone makes every request fail with HTTP -1. Turn off the proxy or start the proxy client."
    }
} else {
    Add-Line "ProxyPort : no proxy configured (direct connection)"
}
Add-Line ""

# ---------- 3. TCP ----------
Add-Line "---- 3. TCP 443 ----"
$tcpOk = Tcp-Test $TARGET 443 8000
if ($tcpOk) { Add-Line "TCP 443   : OK" }
else { Add-Line "TCP 443   : BLOCKED / timeout (firewall, AV, or network not ready)" }
$altOk = Tcp-Test "www.baidu.com" 443 8000
Add-Line ("TCP 443 to www.baidu.com : " + $(if ($altOk) { "OK" } else { "BLOCKED" }))
Add-Line ""

# ---------- 4. TLS ----------
Add-Line "---- 4. TLS handshake + certificate chain ----"
$script:chainErr = "None"
if ($tcpOk) {
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $tcp.BeginConnect($TARGET, 443, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne(8000)) { throw "connect timeout" }
        $tcp.EndConnect($iar)
        $policy = [System.Net.Security.RemoteCertificateValidationCallback]{
            param($sender, $cert, $chain, $errors)
            $script:chainErr = $errors.ToString()
            return $true
        }
        $ssl = New-Object System.Net.Security.SslStream($tcp.GetStream(), $false, $policy)
        $ssl.AuthenticateAsClient($TARGET)
        Add-Line ("Protocol  : " + $ssl.SslProtocol)
        $cert = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($ssl.RemoteCertificate)
        Add-Line ("Subject   : " + $cert.Subject)
        Add-Line ("Issuer    : " + $cert.Issuer)
        Add-Line ("Validity  : " + $cert.NotBefore.ToString("yyyy-MM-dd") + " ~ " + $cert.NotAfter.ToString("yyyy-MM-dd"))
        if ($script:chainErr -eq "None") {
            Add-Line "Chain     : VALID"
        } else {
            Add-Line ("!! Chain  : INVALID -> " + $script:chainErr)
            Add-Line "   Cause: HTTPS interception (AV / corporate gateway), missing root CA, or wrong clock."
        }
        if ((Get-Date) -lt $cert.NotBefore -or (Get-Date) -gt $cert.NotAfter) {
            Add-Line "!! Local clock is outside the certificate validity window."
        }
        $ssl.Dispose()
    } catch {
        Add-Line ("!! TLS    : FAILED -> " + $_.Exception.GetBaseException().Message)
    } finally { $tcp.Close() }
} else {
    Add-Line "TLS       : skipped (TCP blocked)"
}
Add-Line ""

# ---------- 5. HTTP ----------
Add-Line "---- 5. HTTPS requests ----"
foreach ($u in @(("https://" + $TARGET + "/"), "https://www.baidu.com/")) {
    try {
        $r = Invoke-WebRequest -Uri $u -Method Get -TimeoutSec 15 -UseBasicParsing
        Add-Line ("$u -> HTTP " + [int]$r.StatusCode)
    } catch {
        $ex = $_.Exception
        $msg = $ex.Message
        if ($ex.InnerException) { $msg = $msg + " | " + $ex.InnerException.Message }
        Add-Line ("$u -> FAILED : " + $msg)
    }
}
try {
    $r = Invoke-WebRequest -Uri ("https://" + $TARGET + "/billing/meter/get-user-resource-summary") `
        -Method Post -Body "{}" -ContentType "application/json" -TimeoutSec 15 -UseBasicParsing
    Add-Line ("Backend   : HTTP " + [int]$r.StatusCode)
} catch {
    $code = $null
    if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode }
    if ($code) { Add-Line ("Backend   : HTTP $code (network OK, only token/credential missing)") }
    else { Add-Line ("Backend   : request never reached the server -> " + $_.Exception.GetBaseException().Message) }
}
Add-Line ""

$proxyBypass = [System.Net.WebRequest]::DefaultWebProxy
[System.Net.WebRequest]::DefaultWebProxy = $null
try {
    $r = Invoke-WebRequest -Uri ("https://" + $TARGET + "/") -Method Get -TimeoutSec 15 -UseBasicParsing
    Add-Line ("Direct    : HTTP " + [int]$r.StatusCode + "  (proxy bypassed - this is what the widget does)")
} catch {
    Add-Line ("Direct    : FAILED -> " + $_.Exception.GetBaseException().Message)
}
[System.Net.WebRequest]::DefaultWebProxy = $proxyBypass
Add-Line ""

# ---------- 6. IPv4 vs IPv6 preference ----------
Add-Line "---- 6. Misc ----"
try {
    $v6 = @(Get-NetIPAddress -AddressFamily IPv6 -ErrorAction Stop |
            Where-Object { $_.InterfaceAlias -notmatch "Loopback" } |
            Select-Object -First 3 |
            ForEach-Object { $_.InterfaceAlias + "=" + $_.IPAddress })
    Add-Line ("IPv6 bound: " + ($v6 -join "; "))
} catch { }
try {
    $tun = @(Get-NetAdapter -ErrorAction Stop |
             Where-Object { $_.InterfaceDescription -match "tap|tun|wintun|clash|singbox|sing-box|wireguard|vpn" } |
             ForEach-Object { $_.Name + " [" + $_.InterfaceDescription + "] " + $_.Status })
    if ($tun.Count -gt 0) {
        Add-Line ("!! TUN/VPN adapters: " + ($tun -join "; "))
        Add-Line "   These capture traffic at the routing layer. The widget cannot bypass them;"
        Add-Line "   add a DIRECT rule for copilot.tencent.com in the proxy client if needed."
    } else { Add-Line "TUN/VPN adapters: none" }
} catch { }
try {
    $lm = Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters" -Name DisabledComponents -ErrorAction Stop
    Add-Line ("DisabledComponents: " + $lm.DisabledComponents)
} catch { Add-Line "DisabledComponents: default" }
Add-Line ""

Add-Line "========== END =========="
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $dir) { $dir = (Get-Location).Path }
$out = Join-Path $dir ("net-diag-" + (Get-Date -Format "yyyyMMdd-HHmmss") + ".txt")
try { $script:Report | Set-Content -Path $out -Encoding UTF8; Write-Host ("Saved: " + $out) } catch { }
