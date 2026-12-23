# -*- coding: utf-8 -*-
"""把挂件的「模型 + 配置」写进 Cherry Studio（替代原来只写 opencode.json）。

为什么单独一层：
  三个挂件（TRAE / WorkBuddy / 千问）本来就已经把「该暴露哪些模型、名字叫什么、
  上下文多大、倍率多少」算好了，输出成 OpenCode 的 provider 结构。这里不再重算
  一遍业务，只把同一份结构**翻译**成 Cherry Studio 的两张表，保证两边永远一致：

      provider.<id>            ->  user_provider  一行
      provider.<id>.models[*]  ->  user_model     每模型一行

表结构（2026-12-13 从 cherrystudio.sqlite 实测）：
    user_provider(provider_id PK, name, endpoint_configs, api_keys,
                  provider_settings, is_enabled, order_key, created_at, updated_at)
    user_model(id PK = "<provider_id>::<model_id>", provider_id, model_id, name,
               capabilities, input_modalities, output_modalities,
               context_window, max_output_tokens, supports_streaming, reasoning,
               is_enabled, order_key, created_at, updated_at,
               input_modalities_explicit)
    唯一索引：user_model(provider_id, model_id)

安全约定（都很重要，出问题就是「用户模型全没了」）：
  * 只碰自己写过的 provider：id 前缀 + baseUrl 指向本机中转，两条都满足才动手；
  * 写前备份整库（.bak-cherry-<时间戳>）；
  * 默认「先清除、再写入」：本轮要写的 provider 名下旧模型行全部删掉，
    再按这次的能力标记整批插入，避免旧模型 / 旧能力残留；
  * 内容没变就不写盘（provider 行）；模型行因为上面的清除策略每次重写；
  * Cherry Studio 正在跑也照写（用户要求实时同步），但它有内存态，
    库改完最好重开一次 Cherry 才能看到新能力，可用 --force 强写；
  * 全程单事务，失败整体回滚。

模型能力（2026-12-13 用户要求）：
  每个模型都按「文字 + 图片 + 推理」暴露。Cherry 读的是
  capabilities / input_modalities / reasoning.selectableEfforts，
  只写 defaultEffort 时 UI 里思考强度是灰的，所以三个字段一起补齐。

用法：
    python cherry_sync.py --probe                 # 只探测环境与库结构
    python cherry_sync.py --list                  # 列出本工具写入过的 provider
    python cherry_sync.py --remove --kind trae    # 卸载某类 provider
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# 各类挂件写入的 provider id 前缀（与 opencode 那边的约定保持一致）
KIND_PREFIX = {
    "trae": ("trae",),
    "qw": ("qw_", "qwqwork", "qwen_pool"),
    "wb": ("wb", "workbuddy_pool"),
    "mu": ("mu_",),
    "web": ("web-",),
}
KIND_LABEL = {"trae": "TRAE CN", "qw": "千问办公", "wb": "WorkBuddy", "mu": "Muse", "web": "网页AI中转"}


# ------------------------------------------------------------------ 路径
def data_dir() -> str:
    """Cherry Studio 的数据目录。可用 CHERRY_HOME 覆盖（测试/便携版）。"""
    env = os.environ.get("CHERRY_HOME")
    if env:
        return env
    appdata = os.environ.get("APPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Roaming")
    return os.path.join(appdata, "CherryStudio", "Data")


def db_path() -> str:
    return os.path.join(data_dir(), "cherrystudio.sqlite")


def available() -> bool:
    return os.path.isfile(db_path())


def cherry_running() -> bool:
    """Cherry Studio 是否在跑。跑着时外部写入会被它的内存态覆盖。"""
    try:
        r = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Cherry Studio.exe", "/NH"],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return "cherry studio.exe" in (r.stdout or "").lower()
    except Exception:
        return False


# ------------------------------------------------------------------ 翻译
_CAP = {"tool_call": "function-call", "reason": "reasoning", "vision": "image-recognition"}

# 每个模型都按「全能力」暴露：文字 + 图片 + 推理。
# 不再照着挂件的 flag 走，因为那三个 flag 本身就是残的：
#   * 千问 build_models() 把 attachment 固定写成 False，reasoning 压根没给；
#   * TRAE 只给 tool_call，推理档位没传；
#   * WorkBuddy 给了 reasoning=True 但没给档位，而 Cherry 认的是
#     reasoning.selectableEfforts，只写 defaultEffort 时 UI 里思考强度是灰的。
# 结果就是「模型配置不对」：Cherry 里传不了图、也选不了思考强度。
# 用户要求每个模型都有 文字 / 图片 / 推理，所以统一在翻译层补齐；
# 上游真不支持时由中转按自己的规则拒绝，而不是让 Cherry 提前把能力藏掉。
_CAP_ALL = ("function-call", "reasoning", "image-recognition")
_MODALITIES_ALL = ("text", "image")
# Cherry 的档位取值域。**必须包含 xhigh**：TRAE 原生三档是
# light/high/extra_high（→ low/high/xhigh），少了 xhigh 就只剩两档，
# 用户在 UI 里"选到高档"其实是 high 而不是最深的 extra_high。
# 官方 provider-registry 里也有 min(imal)/xhigh 这些值，所以不是自造词。
_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
# 别名归一：不同上游/挂件写过 max、extra_high、extra-high，统一成 Cherry 认的名字
_EFFORT_ALIAS = {"max": "xhigh", "extra_high": "xhigh", "extra-high": "xhigh",
                 "x-high": "xhigh", "highest": "xhigh", "min": "minimal"}

# Cherry 默认 UA 是 `ai-sdk/openai-compatible/2.x ...`，本机中转把「既不是
# WorkBuddy 也不是 OpenCode」的 UA 一律当成第三方 harness 挡掉（403
# unsupported_client）。provider_settings.extraHeaders 是 Cherry 唯一能覆盖
# 出站 UA 的开关，所以每个 provider 都必须带上它，UA 里保留 OpenCode 字样。
# 注意：这一列写成 None 就是「模型配置错误」——2026-12-13 那次全量同步把它
# 洗成 null，Cherry 里所有 wb*/qw_*/trae* 模型立刻 403，教训记在这里。
EXTRA_UA = "OpenCode/1.0 (CherryStudio relay client)"


def _provider_settings() -> str:
    """Cherry 的 provider_settings：只放 extraHeaders.User-Agent。"""
    return json.dumps({"extraHeaders": {"User-Agent": EXTRA_UA}},
                      ensure_ascii=False)


def _caps(m: dict) -> list:
    return list(_CAP_ALL)


def _modalities(m: dict) -> list:
    return list(_MODALITIES_ALL)


def _reasoning_json(m: dict) -> str:
    """Cherry 只认 reasoning.selectableEfforts（非空才显示思考强度开关）。

    挂件给了 variants（{low:{}, high:{}}）就按它列档位，否则给全套；
    档位取值域固定 none/low/medium/high/max，越界的丢掉。
    """
    lv = m.get("variants")
    # 没有档位声明 = 上游是「固定推理」模型（Kuka-T 这种）。
    # 这时不能给全套档位：UI 会列出 7 档，但上游只认一个默认值，
    # 用户选 low/medium 完全没反应，看着就像"选了高档也不思考"。
    # 只给「关 / 开」两档，选开就走上游默认。
    if not isinstance(lv, dict) or not lv:
        if not m.get("reasoning") and not m.get("reason"):
            return "null"
        vals = ["none", "high"]
        return json.dumps({"controls": [{"kind": "effort", "values": vals}],
                           "selectableEfforts": vals,
                           "defaultEffort": "high"}, ensure_ascii=False)
    vals = [e for e in _EFFORTS if e != "none"]
    if isinstance(lv, dict) and lv:
        want = []
        for k in (str(x).strip().lower() for x in lv):
            k = _EFFORT_ALIAS.get(k, k)
            if k in _EFFORTS and k not in want:
                want.append(k)
        # 按全局顺序排序，避免上游给的顺序把 UI 弄成 high/low 这种倒序
        if want:
            vals = [e for e in _EFFORTS if e in want]
    # 有档位就必须给 none（关掉思考），否则用户没法退回"不思考"
    if "none" not in vals:
        vals = ["none"] + vals
    # 默认档位：用户 2026-12-13 明确要求「全部默认强」，所以一律 high。
    # 千问免费档的"省积分"不靠这里关档位，而是由千问中转按 effort 值判断
    # （只有明确选了更强档才真的下发思考），见 qwenwork_relay 的
    # FREE_THINK_EFFORTS。显示与实际在这一点上是刻意分开的。
    default = "high" if "high" in vals else vals[-1]
    return json.dumps({"controls": [{"kind": "effort", "values": vals}],
                       "selectableEfforts": vals,
                       "defaultEffort": default}, ensure_ascii=False)


def _order(prefix: str, i: int) -> str:
    """排序键：两位前缀 + 两位序号，Cherry 按字符串排（"aa09" < "aa10"）。"""
    return "%s%02d" % (prefix, i)


def _now_ms() -> int:
    return int(time.time() * 1000)


# 每轮同步都备份整库，一份 40MB+；不轮转的话两三天就能吃掉几个 G。
_BAK_KEEP = 5


def _rotate_backups(keep: int = _BAK_KEEP) -> None:
    """只留最近 keep 份 cherrystudio.sqlite.bak-cherry-*，多余的删掉。"""
    try:
        d = data_dir()
        files = [os.path.join(d, n) for n in os.listdir(d)
                 if n.startswith("cherrystudio.sqlite.bak-cherry-")]
        files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
        for p in files[keep:]:
            try:
                os.remove(p)
            except OSError:
                pass
    except Exception:
        pass


def _key_id(pid: str, key: str) -> str:
    """apiKey 条目 id 必须稳定：每次随机生成会让 provider 行永远“内容变了”，
    每轮同步都白写一次，还白白把 updated_at 洗一遍（Cherry 靠它判断刷新）。"""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "cherry-key:%s:%s" % (pid, key)))


def to_rows(providers: dict, port: int, kind: str) -> tuple[dict, dict]:
    """把 OpenCode 风格的 provider dict 翻成 (provider_rows, model_rows)。"""
    now = _now_ms()
    label = KIND_LABEL.get(kind, kind)
    prov_rows, model_rows = {}, {}
    for i, (pid, p) in enumerate(sorted(providers.items())):
        opts = p.get("options") or {}
        base = str(opts.get("baseURL") or "http://127.0.0.1:%d/v1" % port)
        key = str(opts.get("apiKey") or "")
        name = str(p.get("name") or "%s · %s" % (label, pid))
        # 可选：provider dict 里声明 presetProviderId / preset_provider_id 那么
        # 写入该值（如 TRAE 设 'opencode' 以让 Cherry Studio 自动发 x-opencode-session）。
        # 不声明仍为 None，不影响千问/WorkBuddy 等其它同步方。
        _preset = p.get("presetProviderId") or p.get("preset_provider_id") or None
        prov_rows[pid] = {
            "provider_id": pid,
            "preset_provider_id": _preset,
            "name": name,
            "logo_key": None,
            "endpoint_configs": json.dumps(
                {"openai-chat-completions": {"baseUrl": base}},
                ensure_ascii=False),
            # Cherry 用这一列判断“这家说的是不是 OpenAI chat-completions 方言”
            # （图片/推理参数怎么塞、developer 角色要不要合并）。留 null 时它靠猜，
            # 猜错就是“模型配置不对”，所以显式写死，且必须与 endpoint_configs 的 key 对得上。
            "default_chat_endpoint": "openai-chat-completions",
            "api_keys": json.dumps(
                [{"id": _key_id(pid, key), "key": key, "isEnabled": True}],
                ensure_ascii=False),
            "auth_config": None,
            # 必须带 extraHeaders（见 EXTRA_UA 注释），写 None 会让 Cherry 用
            # 默认 ai-sdk UA，被本机中转按第三方 harness 403 掉。
            "provider_settings": _provider_settings(),
            "is_enabled": 1,
            "order_key": _order("aa", i),
        }
        models = p.get("models") or {}
        for j, (mid, m) in enumerate(sorted(models.items())):
            if not isinstance(m, dict):
                continue
            limit = m.get("limit") or {}
            model_rows["%s::%s" % (pid, mid)] = {
                "id": "%s::%s" % (pid, mid),
                "provider_id": pid,
                "model_id": str(mid),
                "preset_model_id": None,
                "name": str(m.get("name") or mid),
                "description": None,
                "group": None,
                "capabilities": json.dumps(_caps(m), ensure_ascii=False),
                "input_modalities": json.dumps(_modalities(m), ensure_ascii=False),
                "output_modalities": json.dumps(["text"], ensure_ascii=False),
                "endpoint_types": None,
                "context_window": int(limit.get("context") or 0) or None,
                "max_input_tokens": None,
                "max_output_tokens": int(limit.get("output") or 0) or None,
                "supports_streaming": 1,
                "reasoning": _reasoning_json(m),
                "parameters": None,
                "pricing": None,
                "is_enabled": 1,
                "is_hidden": 0,
                "is_deprecated": 0,
                "order_key": _order("a", j),
                "notes": None,
                "input_modalities_explicit": 1,
                "custom_parameters": None,
                "created_at": now,
                "updated_at": now,
            }
    return prov_rows, model_rows


# ------------------------------------------------------------------ 数据库
_PROV_COLS = (
    "provider_id", "preset_provider_id", "name", "logo_key", "endpoint_configs",
    "default_chat_endpoint", "api_keys", "auth_config", "provider_settings",
    "is_enabled", "order_key",
)
_MODEL_COLS = (
    "id", "provider_id", "model_id", "preset_model_id", "name", "description",
    "group", "capabilities", "input_modalities", "output_modalities",
    "endpoint_types", "context_window", "max_input_tokens", "max_output_tokens",
    "supports_streaming", "reasoning", "parameters", "pricing", "is_enabled",
    "is_hidden", "is_deprecated", "order_key", "notes", "input_modalities_explicit",
    "custom_parameters",
)


def connect(readonly: bool = False) -> sqlite3.Connection:
    p = db_path()
    if not os.path.isfile(p):
        raise SystemExit("找不到 Cherry Studio 数据库：%s" % p)
    if readonly:
        uri = "file:%s?mode=ro" % p.replace("\\", "/")
        con = sqlite3.connect(uri, uri=True, timeout=10)
    else:
        con = sqlite3.connect(p, timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=20000")
    return con


def our_providers(con: sqlite3.Connection, kind: str, port: int) -> list:
    """本工具写入过的 provider id：前缀匹配 + baseUrl 指向本机中转，两条都要满足。"""
    prefixes = KIND_PREFIX.get(kind, ())
    hit = []
    for r in con.execute("select provider_id, endpoint_configs from user_provider"):
        pid = str(r["provider_id"] or "")
        if not any(pid.startswith(p) for p in prefixes):
            continue
        try:
            cfg = json.loads(r["endpoint_configs"] or "{}")
        except Exception:
            cfg = {}
        base = ""
        for v in (cfg or {}).values():
            if isinstance(v, dict) and v.get("baseUrl"):
                base = str(v["baseUrl"])
                break
        if ("127.0.0.1:%d" % port) in base or ("localhost:%d" % port) in base:
            hit.append(pid)
    return hit


def _existing(con, table: str, keycol: str, val) -> dict | None:
    row = con.execute("select * from %s where %s = ?" % (table, keycol), (val,)).fetchone()
    return dict(row) if row else None


def _q(col: str) -> str:
    """列名加双引号：`group` / `order_key` 之类在 SQLite 里是保留字，
    不加引号会 direct 报 near "group": syntax error。"""
    return '"%s"' % col.replace('"', '""')


def _upsert(con, table: str, cols: tuple, row: dict, keycol: str) -> str:
    """返回 written / updated / unchanged。只比较我们关心的列。"""
    cur = _existing(con, table, keycol, row[keycol])
    if cur is None:
        # created_at / updated_at 是 NOT NULL，新插入的必须显式给值
        now = row.get("updated_at") or _now_ms()
        full = dict(row)
        full.setdefault("created_at", now)
        full.setdefault("updated_at", now)
        allcols = list(cols) + [c for c in ("created_at", "updated_at")
                                if c in full]
        ph = ",".join("?" * len(allcols))
        con.execute("insert into %s (%s) values (%s)"
                    % (table, ",".join(_q(c) for c in allcols), ph),
                    [full.get(c) for c in allcols])
        return "written"
    diff = False
    for c in cols:
        if c == keycol:
            continue
        if cur.get(c) != row.get(c):
            diff = True
            break
    if not diff:
        return "unchanged"
    sets = [c for c in cols if c != keycol]
    con.execute("update %s set %s, \"updated_at\"=? where %s = ?"
                % (table, ",".join("%s=?" % _q(c) for c in sets), _q(keycol)),
                [row.get(c) for c in sets] + [row.get("updated_at") or _now_ms(),
                                              row[keycol]])
    return "updated"


def _is_noop(prov_rows: dict, model_rows: dict, kind: str, port: int,
             prune: bool) -> bool:
    """库里的内容 == 这次要写的内容（且没有要清理的东西）就返回 True。"""
    try:
        con = connect(readonly=True)
    except Exception:
        return False
    try:
        for pid, prow in prov_rows.items():
            cur = con.execute(
                'select * from user_provider where "provider_id" = ?',
                (pid,)).fetchone()
            if cur is None:
                return False
            for c in _PROV_COLS:
                if c != "provider_id" and cur[c] != prow.get(c):
                    return False
        for mid, mrow in model_rows.items():
            cur = con.execute(
                'select * from user_model where "id" = ?', (mid,)).fetchone()
            if cur is None:
                return False
            for c in _MODEL_COLS:
                if c != "id" and cur[c] != mrow.get(c):
                    return False
        if prune:
            keep_p = set(prov_rows)
            keep_m = set(model_rows)
            have = our_providers(con, kind, port)
            stale = [p for p in have if p not in keep_p]
            # 和安全阀保持一致：数量没变多时本来就不会删，别把它当成“要写”
            if stale and len(keep_p) >= len(have):
                return False
            if keep_p:
                ph = ",".join("?" * len(keep_p))
                for r in con.execute(
                        'select "id" from user_model where "provider_id" in (%s)'
                        % ph, list(keep_p)):
                    if r["id"] not in keep_m:
                        return False
        return True
    except Exception:
        return False
    finally:
        con.close()


def sync(providers: dict, *, kind: str, port: int,
         dry_run: bool = False, force: bool = True,
         prune: bool = True, reset: bool = True) -> dict:
    """把 providers 写入 Cherry Studio。返回报告。

    providers 结构与 install_opencode.build_plans() 的输出完全一致，
    所以挂件那边只需要多调一次这个函数，业务逻辑零改动。

    无变化快速通道：库里的行和这次要写的一模一样，就直接返回 unchanged，
    不备份、不写盘。挂件是「每 60 秒无条件同步 + models.json 一变就同步」，
    Cherry 库 40MB+，每轮都整库备份会把磁盘写爆。

    reset（默认开）：本轮要写的每个 provider，先删掉它名下的全部旧模型行，
    再整批插入新的。用户 2026-12-13 的要求是「更新模型时把原来的清除」——
    旧模型、旧能力标记（缺图片/推理）不能留下一丝残留。只删本轮确定要写的
    provider，所以账号读不全也不会波及别家。

    prune 的安全阀：只有「本次要写的 provider 数量 >= 已有的」才允许删整个
    provider。账号注册表一时读不出来（登录态过期、文件被占）会让 build_plans()
    返回空或只剩一个账号，照直删就是「用户模型全没了」。这种时候只增不删。
    """
    rep = {"db": db_path(), "kind": kind, "providers": {}, "removed": [],
           "written": 0, "updated": 0, "unchanged": 0, "skipped": "",
           "cherry_running": cherry_running()}

    if not providers:
        rep["skipped"] = "no-providers"
        return rep
    if not available():
        rep["skipped"] = "no-db"
        return rep
    # 用户要求实时同步：Cherry Studio 在跑也直接写库，不做拦截。
    # force 参数仅为兼容旧调用点保留（默认就是“总写”）。

    prov_rows, model_rows = to_rows(providers, port, kind)

    if dry_run:
        # 演练也要把模型数列出来（状态栏/自检都靠它计数）
        for mid, mrow in model_rows.items():
            pid = mrow["provider_id"]
            rep["providers"].setdefault(pid, {"models": 0})
            rep["providers"][pid]["models"] += 1
        return rep

    # 无变化快速通道：不备份、不写盘（挂件每 60 秒会调一次）
    if _is_noop(prov_rows, model_rows, kind, port, prune):
        rep["providers"] = {pid: {"models": 0} for pid in prov_rows}
        for mrow in model_rows.values():
            rep["providers"].setdefault(mrow["provider_id"], {"models": 0})
            rep["providers"][mrow["provider_id"]]["models"] += 1
        rep["unchanged"] = len(prov_rows) + len(model_rows)
        rep["noop"] = True
        return rep

    # 备份：整库副本（含 -wal，否则可能拿到旧的未合并页）
    try:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        bak = db_path() + ".bak-cherry-" + stamp
        con0 = sqlite3.connect(db_path(), timeout=20)
        try:
            con0.execute("PRAGMA wal_checkpoint(FULL)")
        except Exception:
            pass
        con0.close()
        shutil.copy2(db_path(), bak)
        rep["backup"] = bak
        _rotate_backups()
    except Exception as exc:
        rep["skipped"] = "backup-failed: %s" % exc
        return rep

    con = connect()
    try:
        con.execute("BEGIN")
        try:
            if reset:
                # 「先清除原来的」：这些 provider 的旧模型行一条不留，
                # 后面整批 insert，能力标记一定是这次的新值。
                for pid in prov_rows:
                    con.execute('delete from user_model where "provider_id" = ?',
                                (pid,))
                    rep.setdefault("reset", []).append(pid)
            for pid, prow in prov_rows.items():
                st = _upsert(con, "user_provider", _PROV_COLS, prow, "provider_id")
                rep["providers"].setdefault(pid, {"models": 0})
                rep[st] = rep.get(st, 0) + 1
            for mid, mrow in model_rows.items():
                st = _upsert(con, "user_model", _MODEL_COLS, mrow, "id")
                pid = mrow["provider_id"]
                rep.setdefault("providers", {}).setdefault(pid, {"models": 0})
                rep["providers"][pid]["models"] += 1
                rep[st] = rep.get(st, 0) + 1

            if prune:
                keep_p = set(prov_rows)
                keep_m = set(model_rows)
                now_have = our_providers(con, kind, port)
                stale = [p for p in now_have if p not in keep_p]
                if len(keep_p) < len(now_have):
                    # 只能变少 = 很可能只是没读到账号，不是真删；不删，只记账
                    rep["prune_skipped"] = "would-remove-%d-of-%d" % (
                        len(stale), len(now_have))
                    stale = []
                for pid in stale:
                    con.execute('delete from user_model where "provider_id" = ?', (pid,))
                    con.execute('delete from user_provider where "provider_id" = ?', (pid,))
                    rep["removed"].append(pid)
                # 同名 provider 下、已不在选择里的模型也要清掉
                if keep_p:
                    ph = ",".join("?" * len(keep_p))
                    for r in con.execute(
                            'select "id" from user_model where "provider_id" in (%s)' % ph,
                            list(keep_p)).fetchall():
                        if r["id"] not in keep_m:
                            con.execute('delete from user_model where "id" = ?', (r["id"],))
                            rep.setdefault("pruned_models", []).append(r["id"])
            con.commit()
        except Exception:
            con.rollback()
            # 回滚后前面的计数不能算数，否则报告误导（已写入的其实没写）
            for k in ("written", "updated", "unchanged"):
                rep[k] = 0
            rep["providers"] = {}
            rep["removed"] = []
            rep.pop("pruned_models", None)
            rep.pop("prune_skipped", None)
            rep.pop("reset", None)
            raise
    except Exception as exc:
        rep["skipped"] = "write-failed: %s" % exc
        return rep
    finally:
        con.close()
    return rep


def remove(kind: str, port: int) -> int:
    """卸载本工具某类 provider（连同其模型）。"""
    if not available():
        return 0
    con = connect()
    n = 0
    try:
        with con:
            for pid in our_providers(con, kind, port):
                con.execute("delete from user_model where provider_id = ?", (pid,))
                con.execute("delete from user_provider where provider_id = ?", (pid,))
                n += 1
    finally:
        con.close()
    return n


def remove_provider(pid: str, kind: str, port: int) -> int:
    """按 id 卸掉一个 provider（连同它的模型），只动本工具写过的。"""
    if not available():
        return 0
    con = connect()
    try:
        with con:
            if pid not in our_providers(con, kind, port):
                return 0
            con.execute('delete from user_model where "provider_id" = ?', (pid,))
            con.execute('delete from user_provider where "provider_id" = ?', (pid,))
    finally:
        con.close()
    return 1


def _reasoning_obj(text) -> dict | None:
    try:
        d = json.loads(text or "")
        return d if isinstance(d, dict) else None
    except Exception:
        return None


def read_back(kind: str, port: int) -> dict:
    """把库里本工具写过的 provider 还原成 OpenCode 风格，供“配置模型”窗口回读。

    窗口以前靠读 opencode.json 显示“哪些模型已勾选”，改成只写 Cherry 之后
    这个来源就断了。这里把库里的行译回去，UI 代码一行都不用改。
    """
    if not available():
        return {}
    con = connect(readonly=True)
    try:
        ids = our_providers(con, kind, port)
        if not ids:
            return {}
        ph = ",".join("?" * len(ids))
        out = {}
        for r in con.execute(
                'select * from user_provider where "provider_id" in (%s)' % ph,
                ids):
            pid = r["provider_id"]
            try:
                cfg = json.loads(r["endpoint_configs"] or "{}")
            except Exception:
                cfg = {}
            base = ""
            for v in (cfg or {}).values():
                if isinstance(v, dict) and v.get("baseUrl"):
                    base = str(v["baseUrl"])
                    break
            key = ""
            try:
                ks = json.loads(r["api_keys"] or "[]")
                if ks and isinstance(ks[0], dict):
                    key = str(ks[0].get("key") or "")
            except Exception:
                pass
            out[pid] = {"npm": "@ai-sdk/openai-compatible",
                        "name": r["name"],
                        "options": {"baseURL": base, "apiKey": key},
                        "models": {}}
        for r in con.execute(
                'select * from user_model where "provider_id" in (%s) '
                'order by "provider_id", "order_key"' % ph, ids):
            p = out.get(r["provider_id"])
            if not p:
                continue
            try:
                caps = json.loads(r["capabilities"] or "[]")
            except Exception:
                caps = []
            try:
                mods = json.loads(r["input_modalities"] or "[]")
            except Exception:
                mods = []
            ent = {
                "name": r["name"],
                "tool_call": "function-call" in caps,
                "attachment": "image" in mods,
                "reasoning": bool(r["reasoning"]) or ("reasoning" in caps),
                "limit": {"context": int(r["context_window"] or 0),
                          "output": int(r["max_output_tokens"] or 0)},
            }
            robj = _reasoning_obj(r["reasoning"])
            if robj and robj.get("selectableEfforts"):
                ent["variants"] = {str(x): {} for x in robj["selectableEfforts"]}
            p["models"][r["model_id"]] = ent
        return out
    finally:
        con.close()


def remove_kind(kind: str, port: int) -> int:
    """按类别卸载（供挂件调用）：删掉本工具该类写入的全部 provider 与模型。"""
    return remove(kind, port)


def probe() -> dict:
    out = {"db": db_path(), "exists": available(),
           "cherry_running": cherry_running()}
    if not out["exists"]:
        return out
    con = connect(readonly=True)
    try:
        out["db_providers"] = con.execute(
            "select count(*) from user_provider").fetchone()[0]
        out["db_models"] = con.execute(
            "select count(*) from user_model").fetchone()[0]
        rows = []
        for r in con.execute(
                "select provider_id, name, endpoint_configs from user_provider "
                "where preset_provider_id is null order by order_key"):
            try:
                cfg = json.loads(r["endpoint_configs"] or "{}")
            except Exception:
                cfg = {}
            base = ""
            for v in (cfg or {}).values():
                if isinstance(v, dict) and v.get("baseUrl"):
                    base = str(v["baseUrl"])
                    break
            rows.append({"id": r["provider_id"], "name": r["name"], "base": base})
        out["custom_providers"] = rows
    finally:
        con.close()
    return out


def main(argv) -> int:
    if "--probe" in argv:
        print(json.dumps(probe(), ensure_ascii=False, indent=1))
        return 0
    if "--list" in argv:
        for kind, port in (("trae", 8480), ("qw", 8470), ("wb", 8460)):
            if not available():
                print("找不到数据库")
                return 1
            con = connect(readonly=True)
            try:
                ids = our_providers(con, kind, port)
            finally:
                con.close()
            print("%-5s : %s" % (kind, ", ".join(ids) or "（无）"))
        return 0
    if "--remove" in argv:
        kind = "trae"
        for i, a in enumerate(argv):
            if a == "--kind" and i + 1 < len(argv):
                kind = argv[i + 1]
        port = {"trae": 8480, "qw": 8470, "wb": 8460}.get(kind, 8480)
        n = remove(kind, port)
        print("已移除 %d 个 provider（%s）" % (n, kind))
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
