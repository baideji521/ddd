# -*- coding: utf-8 -*-
"""补上响应捕获，看 agent 接口的 SSE 事件格式。"""
import json
import pathlib
import threading
import time

OUT = pathlib.Path(__file__).resolve().parent.parent / "logs" / "capture"
OUT.mkdir(parents=True, exist_ok=True)
LOCK = threading.Lock()

SKIP = ('.png', '.jpg', '.jpeg', '.gif', '.svg', '.woff', '.woff2',
        '.ttf', '.css', '.ico', '.map')

KEY = ('create_agent_task', 'commit_toolcall_result', 'workflow/start',
       'query_history_state', 'agent/v3')


def _w(name, obj):
    try:
        line = json.dumps(obj, ensure_ascii=False) + '\n'
        with LOCK:
            with open(OUT / name, 'a', encoding='utf-8') as f:
                f.write(line)
                f.flush()
    except Exception:
        pass


def request(flow):
    try:
        path = (flow.request.path or '').split('?')[0].lower()
        if path.endswith(SKIP):
            return
        host = flow.request.pretty_host or ''
        if any(x in host for x in ('byteimg', 'ibyteimg', 'gstatic',
                                   'microsoft', 'vsassets')):
            return
        try:
            body = flow.request.get_text(strict=False) or ''
        except Exception:
            body = ''
        _w('all.jsonl', {
            't': time.strftime('%H:%M:%S'),
            'm': flow.request.method,
            'url': flow.request.pretty_url[:300],
            'len': len(body),
            'headers': dict(flow.request.headers),
            'body': body[:100000],
        })
    except Exception:
        pass


def response(flow):
    try:
        url = flow.request.pretty_url or ''
        if not any(k in url for k in KEY):
            return
        try:
            txt = flow.response.get_text(strict=False) or ''
        except Exception:
            txt = ''
        _w('agent_resp.jsonl', {
            't': time.strftime('%H:%M:%S'),
            'url': url[:300],
            'status': flow.response.status_code,
            'headers': dict(flow.response.headers),
            'body': txt[:100000],
        })
    except Exception:
        pass
