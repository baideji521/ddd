Start-Sleep -Seconds 40
$c=Get-NetTCPConnection -LocalPort 8488 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if($c){ Stop-Process -Id $c.OwningProcess -Force; Start-Sleep -Seconds 2 }
Start-Process -FilePath 'D:\hub-runtime\Scripts\pythonw.exe' -ArgumentList 'D:\签到中心\local-agent\server.py' -WorkingDirectory 'D:\签到中心\local-agent' -WindowStyle Hidden -RedirectStandardOutput 'D:\签到中心\local-agent\_a08_restart.log' -RedirectStandardError 'D:\签到中心\local-agent\_a08_restart.err'
'restart_done ' + (Get-Date -Format HH:mm:ss) | Out-File -Append 'D:\签到中心\local-agent\_a08_restart.log'
