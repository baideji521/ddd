import pathlib, subprocess, json, os
# shortcut target via powershell
r = subprocess.run(['powershell','-NoProfile','-WindowStyle','Hidden','-Command',
  "(New-Object -ComObject WScript.Shell).CreateShortcut('C:\\Users\\Administrator\\Desktop\\Cherry Studio.lnk').TargetPath"],
  capture_output=True, text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
print('shortcut target:', r.stdout.strip(), r.stderr[:200])
roots = [pathlib.Path.home()/'AppData'/'Roaming'/'CherryStudio',
         pathlib.Path.home()/'AppData'/'Roaming'/'cherry-studio',
         pathlib.Path.home()/'Documents'/'CherryStudio',
         pathlib.Path(r'D:\CherryStudio'), pathlib.Path(r'D:\cherry-studio')]
for root in roots:
    print(root, root.exists())
    if root.exists():
        for p in list(root.rglob('*'))[:60]:
            print(' ', p)
# search text files for router/server ssh keywords in likely dirs (skip binaries, cap size)
kw = ['路由器','1234567654321','ssh','SSH','服务器连接','netgui','openwrt','OpenWrt']
hits = []
for base in [pathlib.Path.home()/'AppData'/'Roaming', pathlib.Path(r'D:\签到中心'), pathlib.Path(r'D:\ai-browser-helper')]:
    if not base.exists(): continue
    for p in base.rglob('*'):
        if p.is_dir() or p.suffix.lower() not in ('.md','.txt','.json','.yaml','.yml','.toml','.ini','.cfg','.js','.ts','.py'): continue
        if 'node_modules' in str(p) or p.stat().st_size > 2000000: continue
        try: t = p.read_text(encoding='utf-8', errors='ignore')
        except: continue
        if '路由器' in t or '1234567654321' in t:
            hits.append(str(p))
            for line in t.splitlines():
                if any(k in line for k in kw) and 'key' not in line.lower() and 'password' not in line.lower() and '密钥' not in line:
                    print(p.name, '|', line.strip()[:200])
print('HIT FILES', hits[:30])
