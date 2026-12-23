$ErrorActionPreference='Continue'
$log='D:/签到中心/local-agent/_a08_autoresume.log'
function W($m){ ($m + ' ' + (Get-Date -Format HH:mm:ss)) | Out-File -Append $log }
W 'watcher2 start (ignore a08 self)'
$ok=$false
for($i=0;$i -lt 30;$i++){
  try{ $t=(Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8488/api/live' -TimeoutSec 4).Content }catch{ $t='' }
  if($t){ $j=$t|ConvertFrom-Json; $busy=@($j.agents.PSObject.Properties | Where-Object { ($_.Name -ne 'a08') -and ($_.Value.state -eq ([string][char]0x5FD9)) }); if($busy.Count -eq 0){ $ok=$true; break } }
  Start-Sleep -Seconds 5
}
if(-not $ok){ W 'ABORT others busy'; exit 1 }
W 'others all idle -> restart'
$c=Get-NetTCPConnection -LocalPort 8488 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if($c){ Stop-Process -Id $c.OwningProcess -Force; Start-Sleep -Seconds 2 }
Start-Process -FilePath 'D:/hub-runtime/Scripts/pythonw.exe' -ArgumentList 'D:/签到中心/local-agent/server.py' -WorkingDirectory 'D:/签到中心/local-agent' -WindowStyle Hidden -RedirectStandardOutput 'D:/签到中心/local-agent/_a08_restart.log' -RedirectStandardError 'D:/签到中心/local-agent/_a08_restart.err'
Start-Sleep -Seconds 8
try{ $l=(Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8488/api/live' -TimeoutSec 5).Content; $l | Out-File -Encoding utf8 'D:/模型/8号/临时/_a08_after_restart_live.json' }catch{ W ('live read fail ' + $_.Exception.Message) }
W 'restarted'
