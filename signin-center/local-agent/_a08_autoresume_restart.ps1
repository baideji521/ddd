
$ErrorActionPreference='Continue'
Start-Sleep -Seconds 90
function GetLive { try { return (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8488/api/live' -TimeoutSec 4).Content } catch { return '' } }
$allidle=$false
for($i=0;$i -lt 20;$i++){
  $t=GetLive
  if($t -and $t -notmatch '"state":"\u5fd9"' -and $t -notmatch '"state": "\u5fd9"'){ $allidle=$true; break }
  Start-Sleep -Seconds 15
}
if(-not $allidle){ 'ABORT not all idle ' + (Get-Date -Format HH:mm:ss) | Out-File -Append 'D:\签到中心\local-agent\_a08_autoresume.log'; exit 1 }
$c=Get-NetTCPConnection -LocalPort 8488 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if($c){ Stop-Process -Id $c.OwningProcess -Force; Start-Sleep -Seconds 2 }
Start-Process -FilePath 'D:\hub-runtime\Scripts\pythonw.exe' -ArgumentList 'D:\签到中心\local-agent\server.py' -WorkingDirectory 'D:\签到中心\local-agent' -WindowStyle Hidden -RedirectStandardOutput 'D:\签到中心\local-agent\_a08_restart.log' -RedirectStandardError 'D:\签到中心\local-agent\_a08_restart.err'
Start-Sleep -Seconds 8
$l=GetLive
$ev=''
try { $req=[System.Net.HttpWebRequest]::Create('http://127.0.0.1:8488/api/events?since=0'); $req.Timeout=3000; $resp=$req.GetResponse(); $sr=New-Object System.IO.StreamReader($resp.GetResponseStream()); $ev=$sr.ReadToEnd() } catch { $ev='events_read:' + $_.Exception.Message }
('RESTARTED ' + (Get-Date -Format HH:mm:ss)) | Out-File -Append 'D:\签到中心\local-agent\_a08_autoresume.log'
$l | Out-File -Encoding utf8 'D:\模型\8号\临时\_a08_after_restart_live.json'
$ev | Out-File -Encoding utf8 'D:\模型\8号\临时\_a08_after_restart_events.txt'
