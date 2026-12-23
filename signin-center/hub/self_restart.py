"""Self-restart guardian (2026-12-23 Ha): executor spawns this detached child,
it waits 2s, kills ONLY old hub pid (no tree, children/editing untouched),
relaunches hub fresh (full new code incl outer run()), health-checks,
on failure kills new and relaunches backup copy (rollback)."""
import argparse, json, os, subprocess, sys, time, urllib.request

p = argparse.ArgumentParser()
p.add_argument('--old-pid', required=True, help='comma-separated pids')
p.add_argument('--exe', required=True)
p.add_argument('--script', required=True)
p.add_argument('--backup', default='')
p.add_argument('--port', type=int, required=True, help='first hub port to health-check')
p.add_argument('--require-stamp', default='')
p.add_argument('--result', required=True)
p.add_argument('--health-url', default='')
p.add_argument('--env', action='append', default=[])
a = p.parse_args()
t0 = time.time()
old_pids=[int(x) for x in str(a.old_pid).split(',') if x.strip()]
res = {'old_pid': old_pids, 'script': a.script, 'steps': []}
def log(s):
    res['steps'].append({'t_ms': int((time.time()-t0)*1000), 's': s})
def save():
    res['elapsed_ms'] = int((time.time()-t0)*1000)
    try:
        with open(a.result, 'w', encoding='utf-8') as f:
            json.dump(res, f, ensure_ascii=False)
    except Exception:
        pass
def alive(pid):
    r = subprocess.run(['tasklist', '/FI', 'PID eq %d' % pid, '/NH'],
                       capture_output=True, text=True, timeout=15,
                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return str(pid) in (r.stdout or '')
def launch(script):
    env = dict(os.environ)
    for kv in a.env:
        k, _, v = kv.partition('=')
        env[k] = v
    flags = 0x00000008 | 0x00000200 | getattr(subprocess, 'CREATE_NO_WINDOW', 0)  # DETACHED|NEW_GROUP
    proc = subprocess.Popen([a.exe, script], env=env, cwd=os.path.dirname(script) or None,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
    log('launched %s pid=%d' % (script, proc.pid))
    return proc
def health(timeout_s=25):
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        try:
            if a.health_url:
                with urllib.request.urlopen(a.health_url, timeout=5) as r:
                    d = json.loads(r.read().decode('utf-8', 'ignore'))
                last = d
                if d.get('ok') or d.get('status') == 'ok':
                    return d
                time.sleep(0.5); continue
            body = json.dumps({'id': 'selfrestart-health', 'agent': 'guardian',
                               'kind': 'sys', 'tool': 'sysinfo'}).encode()
            req = urllib.request.Request('http://127.0.0.1:%d/cmd' % a.port, body,
                                         {'Content-Type': 'application/json'})
            with urllib.request.urlopen(req, timeout=5) as r:
                d = json.loads(r.read().decode('utf-8', 'ignore'))
            last = d
            if d.get('ok') and (not a.require_stamp or d.get('stamped_by') == a.require_stamp):
                return d
        except Exception as e:
            last = {'error': str(e)[:200]}
        time.sleep(0.5)
    res['health_last'] = {k: last.get(k) for k in ('ok', 'code', 'stamped_by', 'executor', 'error')} if isinstance(last, dict) else last
    return None

try:
    time.sleep(2)
    log('waited 2s, killing old hub pids=%s (no tree)' % old_pids)
    for pid in old_pids:
        subprocess.run(['taskkill', '/PID', str(pid), '/F'],
                       capture_output=True, text=True, timeout=20,
                       creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    for _ in range(40):
        if not any(alive(pid) for pid in old_pids):
            break
        time.sleep(0.25)
    res['old_dead'] = not any(alive(pid) for pid in old_pids)
    log('old_dead=%s' % res['old_dead'])
    time.sleep(0.5)
    new = launch(a.script)
    res['new_pid'] = new.pid
    d = health()
    if d:
        res['ok'] = True
        res['health'] = {k: d.get(k) for k in ('ok', 'code', 'stamped_by', 'executor', 'computer')}
        log('health OK stamped_by=%s' % d.get('stamped_by'))
    else:
        log('health FAILED, rollback')
        res['ok'] = False
        res['rolled_back'] = False
        try:
            subprocess.run(['taskkill', '/PID', str(new.pid), '/F'],
                           capture_output=True, text=True, timeout=20, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        except Exception:
            pass
        time.sleep(0.5)
        if a.backup and os.path.exists(a.backup):
            rb = launch(a.backup)
            res['rollback_pid'] = rb.pid
            d2 = health()
            res['rolled_back'] = bool(d2)
            if d2:
                res['health'] = {k: d2.get(k) for k in ('ok', 'code', 'stamped_by', 'executor', 'computer')}
            log('rollback health=%s' % bool(d2))
except Exception as e:
    res['ok'] = False
    res['error'] = str(e)[:500]
save()
