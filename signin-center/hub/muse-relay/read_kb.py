import pathlib, re
d = pathlib.Path(r'D:\xray-vm\deploy\kb')
print('exists', d.exists())
if d.exists():
    for p in sorted(d.iterdir()): print(p.name, p.stat().st_size)
    for name in ['02-服务器-隧道与落地.md','05-服务器最终状态与2026-12-16排障结论（IPv6关闭_BBR_routeOnly）.md']:
        p = d/name
        if not p.exists():
            cand=[x for x in d.iterdir() if x.name.startswith(name[:2])]
            p=cand[0] if cand else p
        if p.exists():
            t=p.read_text(encoding='utf-8',errors='ignore')
            t=re.sub(r'(?i)(password|passwd|pass|密钥|token|uuid|private[_ ]?key|secret)[^\n]{0,80}', r'\1 [已隐去]', t)
            print('====',p.name,len(t)); print(t[:6000])
