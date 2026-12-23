# -*- coding: utf-8 -*-
"""用官方 config.json schema 校验我们写进 opencode.json 的 provider。

防止再出现"加了不合法字段 → 整个 provider 校验失败 → 模型全部消失"。
"""
import json
import pathlib
import urllib.request

SCHEMA_URL = 'https://opencode.ai/config.json'
CACHE = pathlib.Path(r'C:\Users\Administrator\AppData\Local\Temp\opencode\config_schema.json')


def get_schema():
    """优先读本地缓存，没有再联网拉（并缓存）。

    联网失败时若缓存存在也照用；都没有就抛错，让调用方降级。
    """
    if CACHE.exists() and CACHE.stat().st_size > 1000:
        try:
            return json.loads(CACHE.read_text(encoding='utf-8'))
        except Exception:
            pass
    try:
        import urllib.request as _u
        req = _u.Request(SCHEMA_URL, headers={'User-Agent': 'Mozilla/5.0'})
        with _u.urlopen(req, timeout=20) as r:
            raw = r.read().decode('utf-8')
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(raw, encoding='utf-8')
        return json.loads(raw)
    except Exception:
        raise


def main():
    schema = get_schema()
    cfg_p = pathlib.Path.home() / '.config/opencode/opencode.json'
    doc = json.loads(cfg_p.read_text(encoding='utf-8'))

    try:
        import jsonschema
    except Exception:
        print('没装 jsonschema，只能做手工检查')
        jsonschema = None

    if jsonschema:
        v = jsonschema.Draft202012Validator(schema)
        errs = sorted(v.iter_errors(doc), key=lambda e: list(e.path))
        if not errs:
            print('schema 校验通过')
        else:
            print('schema 校验失败 %d 处：' % len(errs))
            for e in errs[:12]:
                print('  path=%s' % list(e.path))
                print('    %s' % str(e.message)[:200])
            return 1
        return 0

    # 手工检查：只查我们关心的字段
    model_schema = (schema.get('$defs', {}).get('ProviderConfig', {})
                    .get('properties', {}).get('models', {})
                    .get('additionalProperties', {}).get('properties', {}))
    allowed = set(model_schema)
    bad = 0
    for pid, p in (doc.get('provider') or {}).items():
        if not pid.startswith('trae'):
            continue
        for mid, m in (p.get('models') or {}).items():
            extra = set(m) - allowed
            if extra:
                print('  !! %s/%s 有非法字段: %s' % (pid, mid, sorted(extra)))
                bad += 1
            v = m.get('variants')
            if v is not None and not isinstance(v, dict):
                print('  !! %s/%s variants 不是对象: %r' % (pid, mid, type(v)))
                bad += 1
    print('手工检查：%d 个问题（允许字段见 schema）' % bad)
    return 0 if bad == 0 else 1


if __name__ == '__main__':
    raise SystemExit(main())
