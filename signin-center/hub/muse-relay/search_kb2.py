import sqlite3, pathlib, shutil, tempfile, os
src = pathlib.Path.home()/'AppData'/'Roaming'/'CherryStudio'/'Data'/'cherrystudio.sqlite'
tmp = pathlib.Path(tempfile.mkdtemp())/'c.sqlite'
shutil.copy(src, tmp)
for suf in ('-wal','-shm'):
    p = pathlib.Path(str(src)+suf)
    if p.exists(): shutil.copy(p, str(tmp)+suf)
con = sqlite3.connect(tmp); cur = con.cursor()
tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'")]
print('tables', tables)
for t in tables:
    cols = [r[1] for r in cur.execute(f'PRAGMA table_info("{t}")')]
    for c in cols:
        try:
            rows = cur.execute(f'SELECT "{c}" FROM "{t}" WHERE CAST("{c}" AS TEXT) LIKE ?', ('%路由器服务器%',)).fetchall()
        except Exception: continue
        for (v,) in rows[:5]:
            s = str(v)
            print('HIT', t, c, len(s))
            print(s[:3000])
            print('---')
