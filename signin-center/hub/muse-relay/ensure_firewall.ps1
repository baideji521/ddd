# Executor firewall auto-allow (2026-12-22 Ha):
# - Firewall profiles all off: skip, do nothing.
# - Firewall on: ensure inbound TCP allow rule for the executor's actual ports.
# - Rule already present: do nothing (no UAC prompt on later starts).
# - Rule missing: relaunch elevated once (UAC) to add it. Never disables firewall.
param(
  [Parameter(Mandatory=$true)][string]$RuleName,
  [Parameter(Mandatory=$true)][string]$LocalPort,
  [switch]$ElevatedRetry
)
$ErrorActionPreference = 'Stop'

function Test-RuleOk {
  $rule = Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue |
    Where-Object { $_.Enabled -eq 'True' -and $_.Direction -eq 'Inbound' -and $_.Action -eq 'Allow' } |
    Select-Object -First 1
  if (-not $rule) { return $false }
  $pf = $rule | Get-NetFirewallPortFilter -ErrorAction SilentlyContinue
  if (-not $pf) { return $false }
  $have = @($pf.LocalPort) -join ','
  $want = @($LocalPort -split ',' | ForEach-Object { $_.Trim() }) -join ','
  return ($have -eq $want)
}

try {
  $enabledProfiles = @(Get-NetFirewallProfile -ErrorAction Stop | Where-Object { $_.Enabled -eq $true -or $_.Enabled -eq 'True' })
  if ($enabledProfiles.Count -eq 0) {
    Write-Output "FIREWALL_OFF_SKIP rule=$RuleName ports=$LocalPort"
    exit 0
  }
  if (Test-RuleOk) {
    Write-Output "RULE_EXISTS rule=$RuleName ports=$LocalPort"
    exit 0
  }
  $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
  $principal = New-Object Security.Principal.WindowsPrincipal($identity)
  $isAdmin = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
  if (-not $isAdmin) {
    if ($ElevatedRetry) { Write-Output "ELEVATION_FAILED rule=$RuleName"; exit 3 }
    $args = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$PSCommandPath`" -RuleName `"$RuleName`" -LocalPort `"$LocalPort`" -ElevatedRetry"
    try {
      $p = Start-Process powershell.exe -ArgumentList $args -Verb RunAs -WindowStyle Hidden -Wait -PassThru
    } catch {
      Write-Output "UAC_DECLINED rule=$RuleName ports=$LocalPort"
      exit 3
    }
    if (Test-RuleOk) {
      Write-Output "RULE_ADDED_ELEVATED rule=$RuleName ports=$LocalPort"
      exit 0
    }
    Write-Output "RULE_ADD_FAILED rule=$RuleName ports=$LocalPort exit=$($p.ExitCode)"
    exit 3
  }
  # Elevated: replace any stale rule with same name, then add fresh allow rule.
  Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule -ErrorAction SilentlyContinue
  New-NetFirewallRule -DisplayName $RuleName -Direction Inbound -Action Allow `
    -Protocol TCP -LocalPort ($LocalPort -split ',') -Profile Any `
    -RemoteAddress LocalSubnet -Enabled True | Out-Null
  if (Test-RuleOk) {
    Write-Output "RULE_ADDED rule=$RuleName ports=$LocalPort"
    exit 0
  }
  Write-Output "RULE_ADD_FAILED rule=$RuleName ports=$LocalPort"
  exit 3
} catch {
  Write-Output "FIREWALL_ERROR rule=$RuleName ports=$LocalPort error=$($_.Exception.Message)"
  exit 3
}
