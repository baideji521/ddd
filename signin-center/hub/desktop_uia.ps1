param([string]$Tool,[string]$ArgsB64,[switch]$Loop)
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$OutputEncoding=[Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Drawing
Add-Type -AssemblyName System.Windows.Forms
if(-not ('Win32' -as [type])){ Add-Type @"
using System; using System.Runtime.InteropServices;
public class Win32 {
 [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
 [DllImport("user32.dll")] public static extern bool SetCursorPos(int x,int y);
 [DllImport("user32.dll")] public static extern void mouse_event(uint f,int x,int y,uint d,IntPtr e);
 [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
 [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h,uint m,IntPtr w,IntPtr l);
 [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h,out uint pid);
 [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a,uint b,bool attach);
 [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
 [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h,int cmd);
 [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
 [DllImport("user32.dll")] public static extern void keybd_event(byte vk,byte scan,uint flags,IntPtr extra);
 [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h,IntPtr after,int x,int y,int cx,int cy,uint flags);
 [DllImport("user32.dll")] public static extern void SwitchToThisWindow(IntPtr h,bool altTab);
 [DllImport("user32.dll")] public static extern IntPtr SetActiveWindow(IntPtr h);
 [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
}
"@ }
function Invoke-Desktop($Tool,$ArgsB64){
try {
$a=@{}
if($ArgsB64){ $a=([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($ArgsB64)) | ConvertFrom-Json) }
function Get-Prop($o,$n,$d=$null){ if($null -eq $o){return $d}; $p=$o.PSObject.Properties[$n]; if($p){return $p.Value}; return $d }
$AE=[System.Windows.Automation.AutomationElement]
$Root=$AE::RootElement
function Bounds($el){ $r=$el.Current.BoundingRectangle; if([double]::IsInfinity($r.X)){return $null}; return @{x=[int]$r.X;y=[int]$r.Y;w=[int]$r.Width;h=[int]$r.Height} }
function WinInfo($el){ return @{hwnd=[int64]$el.Current.NativeWindowHandle;name=$el.Current.Name;class=$el.Current.ClassName;bounds=(Bounds $el);enabled=[bool]$el.Current.IsEnabled;focused=[bool]$el.Current.HasKeyboardFocus} }
function Get-Windows {
  $els=$Root.FindAll([System.Windows.Automation.TreeScope]::Children,[System.Windows.Automation.Condition]::TrueCondition)
  $out=@(); foreach($e in $els){ if($e.Current.NativeWindowHandle -ne 0 -and $e.Current.Name){ $out+=WinInfo $e } }
  return $out
}
function Find-Window {
  $hwnd=Get-Prop $a 'hwnd'; $title=Get-Prop $a 'title'; $contains=Get-Prop $a 'titleContains'
  $els=$Root.FindAll([System.Windows.Automation.TreeScope]::Children,[System.Windows.Automation.Condition]::TrueCondition)
  foreach($e in $els){
    if($hwnd -and [int64]$e.Current.NativeWindowHandle -eq [int64]$hwnd){ return $e }
    if($title -and $e.Current.Name -eq $title){ return $e }
    if($contains -and $e.Current.Name -like "*$contains*"){ return $e }
  }
  if(-not $hwnd -and -not $title -and -not $contains){
    $fg=[Win32]::GetForegroundWindow()
    foreach($e in $els){ if([int64]$e.Current.NativeWindowHandle -eq [int64]$fg){ return $e } }
  }
  return $null
}
function Bring-Front($hwndLong){
  $h=[IntPtr][int64]$hwndLong
  for($try=0;$try -lt 4;$try++){
    if([Win32]::GetForegroundWindow() -eq $h){ return $true }
    if([Win32]::IsIconic($h)){ [Win32]::ShowWindow($h,9) | Out-Null } else { [Win32]::ShowWindow($h,5) | Out-Null }
    # Alt tap unlocks Windows foreground lock for background callers
    [Win32]::keybd_event(0x12,0,0,[IntPtr]::Zero); [Win32]::keybd_event(0x12,0,2,[IntPtr]::Zero)
    $fg=[Win32]::GetForegroundWindow(); $pid1=0; $pid2=0
    $fgThread=[Win32]::GetWindowThreadProcessId($fg,[ref]$pid1)
    $tgtThread=[Win32]::GetWindowThreadProcessId($h,[ref]$pid2)
    $curThread=[Win32]::GetCurrentThreadId()
    $att1=$false; $att2=$false
    try{
      if($fgThread -and $fgThread -ne $curThread){ $att1=[Win32]::AttachThreadInput($curThread,$fgThread,$true) }
      if($tgtThread -and $tgtThread -ne $curThread){ $att2=[Win32]::AttachThreadInput($curThread,$tgtThread,$true) }
      [Win32]::BringWindowToTop($h) | Out-Null
      [Win32]::SetForegroundWindow($h) | Out-Null
      [Win32]::SetActiveWindow($h) | Out-Null
    } finally {
      if($att2){ [Win32]::AttachThreadInput($curThread,$tgtThread,$false) | Out-Null }
      if($att1){ [Win32]::AttachThreadInput($curThread,$fgThread,$false) | Out-Null }
    }
    Start-Sleep -Milliseconds 150
    if([Win32]::GetForegroundWindow() -eq $h){ return $true }
    # z-order raise via topmost toggle, then SwitchToThisWindow as last resort
    [Win32]::SetWindowPos($h,[IntPtr](-1),0,0,0,0,0x0003) | Out-Null
    [Win32]::SetWindowPos($h,[IntPtr](-2),0,0,0,0,0x0003) | Out-Null
    [Win32]::SwitchToThisWindow($h,$true)
    Start-Sleep -Milliseconds 150
    if([Win32]::GetForegroundWindow() -eq $h){ return $true }
  }
  return ([Win32]::GetForegroundWindow() -eq $h)
}
function ElInfo($el,$ref){
  $ct=$el.Current.ControlType.ProgrammaticName -replace '^ControlType\.',''
  $info=@{ref=$ref;name=$el.Current.Name;controlType=$ct;automationId=$el.Current.AutomationId;class=$el.Current.ClassName;bounds=(Bounds $el);enabled=[bool]$el.Current.IsEnabled;focused=[bool]$el.Current.HasKeyboardFocus;offscreen=[bool]$el.Current.IsOffscreen}
  $pat=$null
  if($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern,[ref]$pat)){
    if($el.Current.IsPassword){ $info.value='[password]' } else { $v=[string]$pat.Current.Value; if($v.Length -gt 200){$v=$v.Substring(0,200)}; $info.value=$v }
    $info.readOnly=[bool]$pat.Current.IsReadOnly
  }
  if($el.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern,[ref]$pat)){ $info.toggle=[string]$pat.Current.ToggleState }
  if($el.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern,[ref]$pat)){ $info.selected=[bool]$pat.Current.IsSelected }
  if($el.TryGetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern,[ref]$pat)){ $info.expand=[string]$pat.Current.ExpandCollapseState }
  return $info
}
function ElInfoCached($el,$ref){
  $info=@{ref=$ref}
  try{
    $r=$el.Cached.BoundingRectangle
    $b=$null
    if(-not [double]::IsInfinity($r.X)){ $b=@{x=[int]$r.X;y=[int]$r.Y;w=[int]$r.Width;h=[int]$r.Height} }
    $ct=$el.Cached.ControlType.ProgrammaticName -replace '^ControlType\.',''
    $info.name=$el.Cached.Name
    $info.controlType=$ct
    $info.automationId=$el.Cached.AutomationId
    $info.class=$el.Cached.ClassName
    $info.bounds=$b
    $info.enabled=[bool]$el.Cached.IsEnabled
    $info.focused=[bool]$el.Cached.HasKeyboardFocus
    $info.offscreen=[bool]$el.Cached.IsOffscreen
    $pat=$null
    if($el.TryGetCachedPattern([System.Windows.Automation.ValuePattern]::Pattern,[ref]$pat)){
      if($el.Cached.IsPassword){ $info.value='[password]' } else { $v=[string]$pat.Cached.Value; if($v.Length -gt 200){$v=$v.Substring(0,200)}; $info.value=$v }
      $info.readOnly=[bool]$pat.Cached.IsReadOnly
    }
    if($el.TryGetCachedPattern([System.Windows.Automation.TogglePattern]::Pattern,[ref]$pat)){ $info.toggle=[string]$pat.Cached.ToggleState }
    if($el.TryGetCachedPattern([System.Windows.Automation.SelectionItemPattern]::Pattern,[ref]$pat)){ $info.selected=[bool]$pat.Cached.IsSelected }
    if($el.TryGetCachedPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern,[ref]$pat)){ $info.expand=[string]$pat.Cached.ExpandCollapseState }
  } catch { $info.error=$_.Exception.Message }
  return $info
}
function Get-Elements($win,$limit){
  $cr=New-Object System.Windows.Automation.CacheRequest
  foreach($p in @([System.Windows.Automation.AutomationElement]::NameProperty,[System.Windows.Automation.AutomationElement]::AutomationIdProperty,[System.Windows.Automation.AutomationElement]::ClassNameProperty,[System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.AutomationElement]::BoundingRectangleProperty,[System.Windows.Automation.AutomationElement]::IsEnabledProperty,[System.Windows.Automation.AutomationElement]::HasKeyboardFocusProperty,[System.Windows.Automation.AutomationElement]::IsOffscreenProperty,[System.Windows.Automation.AutomationElement]::IsPasswordProperty,[System.Windows.Automation.ValuePattern]::ValueProperty,[System.Windows.Automation.ValuePattern]::IsReadOnlyProperty,[System.Windows.Automation.TogglePattern]::ToggleStateProperty,[System.Windows.Automation.SelectionItemPattern]::IsSelectedProperty,[System.Windows.Automation.ExpandCollapsePattern]::ExpandCollapseStateProperty)){ try{ $cr.Add($p) }catch{} }
  foreach($pt in @([System.Windows.Automation.ValuePattern]::Pattern,[System.Windows.Automation.TogglePattern]::Pattern,[System.Windows.Automation.SelectionItemPattern]::Pattern,[System.Windows.Automation.ExpandCollapsePattern]::Pattern)){ try{ $cr.Add($pt) }catch{} }
  $els=$null; $cr.Push()
  try { $els=$win.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition) }
  finally { $cr.Pop() }
  $out=@(); $ref=0
  foreach($e in $els){
    if($out.Count -ge $limit){ break }
    $n=$e.Cached.Name; $aid=$e.Cached.AutomationId; $r=$e.Cached.BoundingRectangle
    if(-not $n -and -not $aid -and ([double]::IsInfinity($r.X) -or $r.Width -eq 0)){ continue }
    $ref++; $out+=ElInfoCached $e $ref
  }
  return @{total=$els.Count;shown=$out.Count;elements=$out}
}function Find-Element($win){
  $name=Get-Prop $a 'name'; $ct=Get-Prop $a 'controlType'; $aid=Get-Prop $a 'automationId'
  $occ=[int](Get-Prop $a 'occurrence' 1); $seen=0
  $els=$win.FindAll([System.Windows.Automation.TreeScope]::Descendants,[System.Windows.Automation.Condition]::TrueCondition)
  foreach($e in $els){
    if($name -and $e.Current.Name -ne $name){ continue }
    if($aid -and $e.Current.AutomationId -ne $aid){ continue }
    if($ct -and (($e.Current.ControlType.ProgrammaticName -replace '^ControlType\.','') -ne $ct)){ continue }
    $seen++; if($seen -eq $occ){ return $e }
  }
  return $null
}
$result=$null
switch($Tool){
 'windows' { $w=Get-Windows; $result=@{ok=$true;code='OK';windows=$w;count=$w.Count;foreground=[int64][Win32]::GetForegroundWindow()} }
 'snapshot' {
   $win=Find-Window; if(-not $win){ $result=@{ok=$false;code='E2006';error='window not found'}; break }
   $limit=[int](Get-Prop $a 'limit' 300); if($limit -gt 1000){$limit=1000}
   $s=Get-Elements $win $limit
   $result=@{ok=$true;code='OK';window=(WinInfo $win);total=$s.total;shown=$s.shown;elements=$s.elements}
 }
 'click' {
   $x=Get-Prop $a 'x'; $y=Get-Prop $a 'y'; $via='mouse'
   if($null -eq $x){
     $win=Find-Window; if(-not $win){ $result=@{ok=$false;code='E2006';error='window not found'}; break }
     $el=Find-Element $win; if(-not $el){ $result=@{ok=$false;code='E2006';error='element not found'}; break }
     $pat=$null
     if($el.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern,[ref]$pat)){ $pat.Invoke(); $via='invoke' }
     elseif($el.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern,[ref]$pat)){ $pat.Toggle(); $via='toggle' }
     elseif($el.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern,[ref]$pat)){ $pat.Select(); $via='select' }
     else { $b=Bounds $el; if(-not $b){ $result=@{ok=$false;code='E2006';error='element has no bounds'}; break }; $x=$b.x+[int]($b.w/2); $y=$b.y+[int]($b.h/2) }
     if($via -ne 'mouse'){ Start-Sleep -Milliseconds 200; $result=@{ok=$true;code='OK';via=$via;clicked=(ElInfo $el 0)}; break }
   }
   [Win32]::SetCursorPos([int]$x,[int]$y) | Out-Null
   [Win32]::mouse_event(0x0002,0,0,0,[IntPtr]::Zero); [Win32]::mouse_event(0x0004,0,0,0,[IntPtr]::Zero)
   Start-Sleep -Milliseconds 200
   $result=@{ok=$true;code='OK';via='mouse';x=[int]$x;y=[int]$y}
 }
 'type' {
   $text=[string](Get-Prop $a 'text' ''); if(-not $text){ $result=@{ok=$false;code='E1004';error='empty text'}; break }
   $win=Find-Window; if(-not $win){ $result=@{ok=$false;code='E2006';error='window not found'}; break }
   $el=Find-Element $win; if(-not $el){ $result=@{ok=$false;code='E2006';error='element not found'}; break }
   try{ $el.SetFocus() }catch{}
   $pat=$null; $via='sendkeys'
   if($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern,[ref]$pat) -and -not $pat.Current.IsReadOnly){
     $new=$text; if(Get-Prop $a 'append'){ $new=[string]$pat.Current.Value+$text }
     $pat.SetValue($new); $via='value'
   } else {
     $esc=$text -replace '([+^%~(){}[\]])', '{$1}'
     [System.Windows.Forms.SendKeys]::SendWait($esc)
   }
   Start-Sleep -Milliseconds 150
   $result=@{ok=$true;code='OK';via=$via;length=$text.Length;element=(ElInfo $el 0)}
 }
 'press' {
   $keys=[string](Get-Prop $a 'keys' ''); if(-not $keys){ $result=@{ok=$false;code='E1004';error='empty keys'}; break }
   $map=@{'Enter'='{ENTER}';'Tab'='{TAB}';'Escape'='{ESC}';'Backspace'='{BACKSPACE}';'Delete'='{DELETE}';'Up'='{UP}';'Down'='{DOWN}';'Left'='{LEFT}';'Right'='{RIGHT}';'Home'='{HOME}';'End'='{END}';'Control+a'='^a';'Control+c'='^c';'Control+v'='^v';'Control+s'='^s';'Alt+F4'='%{F4}'}
   $sk=if($map.ContainsKey($keys)){$map[$keys]}else{$keys}
   [System.Windows.Forms.SendKeys]::SendWait($sk); Start-Sleep -Milliseconds 150
   $result=@{ok=$true;code='OK';keys=$keys}
 }
 'focus' {
   $win=Find-Window; if(-not $win){ $result=@{ok=$false;code='E2006';error='window not found'}; break }
   $hwnd=[int64]$win.Current.NativeWindowHandle
   $brought=Bring-Front $hwnd
   try{ $win.SetFocus() }catch{}; Start-Sleep -Milliseconds 100
   $fg=[int64][Win32]::GetForegroundWindow()
   if($fg -eq $hwnd){ $result=@{ok=$true;code='OK';broughtFront=$true;window=(WinInfo $win);foreground=$fg} }
   else { $result=@{ok=$false;code='E2006';error="focus failed foreground=$fg target=$hwnd";broughtFront=$false;window=(WinInfo $win);foreground=$fg} }
 }
 'close' {
   $win=Find-Window; if(-not $win){ $result=@{ok=$false;code='E2006';error='window not found'}; break }
   $name=$win.Current.Name; $pat=$null
   if($win.TryGetCurrentPattern([System.Windows.Automation.WindowPattern]::Pattern,[ref]$pat)){ $pat.Close() }
   else { [Win32]::PostMessage([IntPtr][int64]$win.Current.NativeWindowHandle,0x0010,[IntPtr]::Zero,[IntPtr]::Zero) | Out-Null }
   Start-Sleep -Milliseconds 400
   $result=@{ok=$true;code='OK';closed=$name}
 }
 'launch' {
   $path=[string](Get-Prop $a 'path' ''); if(-not $path){ $result=@{ok=$false;code='E1005';error='launch needs path'}; break }
   $procArgs=Get-Prop $a 'args'
   # args may be string or array; explorer drive/folder: use /e, quoting so D:\ opens D: not Documents
   $argStr=''
   if($procArgs -is [System.Array]){ $argStr=($procArgs | ForEach-Object { '"'+([string]$_).TrimEnd('\')+'"' }) -join ' ' }
   elseif($procArgs){ $argStr='"'+([string]$procArgs).TrimEnd('\')+'"' }
   if($path -match 'explorer' -and $argStr){ $argStr='/e,'+$argStr }
   if($argStr){ $p=Start-Process $path -ArgumentList $argStr -PassThru } else { $p=Start-Process $path -PassThru }
   # poll max 900ms for a focused/new window instead of fixed 1200ms sleep
   $wins=@(); for($i=0;$i -lt 6;$i++){ Start-Sleep -Milliseconds 150; $wins=Get-Windows; if($wins | Where-Object { $_.focused }){ break } }
   $foc=$wins | Where-Object { $_.focused } | Select-Object -First 1
   $focName=$null; if($foc){ $focName=$foc.name; if([int64][Win32]::GetForegroundWindow() -ne [int64]$foc.hwnd){ Bring-Front ([int64]$foc.hwnd) | Out-Null } }
   $result=@{ok=$true;code='OK';pid=$p.Id;focusedWindow=$focName;foreground=[int64][Win32]::GetForegroundWindow();windows=$wins}
 }
 'screenshot' {
   $fmt=[string](Get-Prop $a 'format' 'jpeg'); $quality=[int](Get-Prop $a 'quality' 72); $scale=[double](Get-Prop $a 'scale' 0.75)
   if($scale -le 0 -or $scale -gt 1){ $scale=0.75 }
   $b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds
   $bmp=New-Object System.Drawing.Bitmap($b.Width,$b.Height)
   $g=[System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size)
   $ow=[int]($b.Width*$scale); $oh=[int]($b.Height*$scale)
   $out=New-Object System.Drawing.Bitmap($ow,$oh); $g2=[System.Drawing.Graphics]::FromImage($out)
   $g2.InterpolationMode='HighQualityBicubic'; $g2.DrawImage($bmp,0,0,$ow,$oh)
   $ext=if($fmt -eq 'png'){'png'}else{'jpg'}
   $file=Join-Path $env:TEMP ('desktop-shot-'+(Get-Date -Format 'yyyyMMddHHmmss')+'.'+$ext)
   if($ext -eq 'png'){ $out.Save($file,[System.Drawing.Imaging.ImageFormat]::Png) }
   else { $enc=[System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() | Where-Object { $_.MimeType -eq 'image/jpeg' }
     $ep=New-Object System.Drawing.Imaging.EncoderParameters(1); $ep.Param[0]=New-Object System.Drawing.Imaging.EncoderParameter([System.Drawing.Imaging.Encoder]::Quality,[int64]$quality)
     $out.Save($file,$enc,$ep) }
   $result=@{ok=$true;code='OK';file=$file;width=$ow;height=$oh;format=$ext;bytes=(Get-Item $file).Length}
   $g.Dispose();$g2.Dispose();$bmp.Dispose();$out.Dispose()
 }
 default { $result=@{ok=$false;code='E1003';error="unknown desktop tool: $Tool"} }
}
return ($result | ConvertTo-Json -Depth 8 -Compress)
} catch {
  return (@{ok=$false;code='E9999';error=$_.Exception.Message} | ConvertTo-Json -Compress)
}
}
if($Loop){
  [Console]::Out.WriteLine('READY'); [Console]::Out.Flush()
  while($true){ $line=[Console]::In.ReadLine(); if($null -eq $line){break}; if(-not $line.Trim()){continue}; $parts=$line -split "`t",2; $out=Invoke-Desktop $parts[0] $parts[1]; [Console]::Out.WriteLine($out); [Console]::Out.Flush() }
} else { Invoke-Desktop $Tool $ArgsB64 }
