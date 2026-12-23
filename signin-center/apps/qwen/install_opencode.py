# -*- coding: utf-8 -*-
"""把千问办公的模型注册进 Cherry Studio（与 WorkBuddy 同款：按账号一个 provider）。

结构对齐 WorkBuddy：

    provider["qw_<账号>"] = {
        "npm": "@ai-sdk/openai-compatible",
        "name": "千问办公 · <账号>",
        "options": {
            "baseURL": "http://127.0.0.1:8470/v1",
            "apiKey": "<REDACTED>"        ← 中转用它选账号 / 决定破甲档位
        },
        "models": { ... }
    }

另外保留一个默认 provider `qwqwork`（apiKey=qwqwork-local），
它跟随客户端当前登录的账号，没绑定多账号时也能直接用。

落点只有 Cherry Studio 的 user_provider / user_model 两张表，
opencode.json 完全不读也不写（用户 2026-12-13 要求：根除旧落点）。

用法：
    python install_opencode.py                 # 按账号全部写入
    python install_opencode.py --dry           # 只看结果不写
    python install_opencode.py --remove        # 卸载本工具写入的全部 provider
    python install_opencode.py --port 8470
"""

import argparse
import json
import os
import sys
import time

# 子进程输出统一 UTF-8，避免 IDE/挂件里中文乱码
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))

PORT = 8470
DEFAULT_PROVIDER = "qwqwork"
ACCOUNT_PREFIX = "qw_"

# 模型清单：(id, 显示名, 真实上下文, 真实最大输出, 消耗档位)
# 消耗档位对齐客户端模型菜单：免费 / 极低 / 较低 / 适中 / 较高
# flash = 客户端「标准（会员限免）」，实测连续调用余额不扣
MODELS = [
    # flash/pro 客户端 context_config 默认 1M（200K/400K/1M 三档，1M 为默认），
    # 2026-12-14 从客户端 catalog 日志确认；与 qwenwork_relay.py 的 ctx 保持一致。
    ("flash",               "标准（会员限免）",     1000000, 64000, "免费"),
    ("pro",                 "高级",                1000000, 64000, "适中"),
    ("qwen4-max",           "Qwen4-Max",           1000000, 64000, "较高"),
    ("qwen3.8-max",         "Qwen3.8-Max",         1000000, 64000, "较高"),
    ("qwen3.8-max-preview", "Qwen3.8-Max-Preview", 1000000, 64000, "较高"),
    ("qwen3.8-flash",       "Qwen3.8-Flash",       1000000, 64000, "极低"),
    ("qwen3.7-plus",        "Qwen3.7-Plus",         200000, 64000, "较低"),
    # DeepSeek 系列
    ("deepseek-flash",      "DeepSeek-Flash",       200000, 64000, "较低"),
    ("deepseek-v4-pro",     "DeepSeek-V4-Pro",      200000, 64000, "适中"),
    ("deepseek-v4-flash",   "DeepSeek-V4-Flash",    200000, 64000, "较低"),
    ("deepseek-v4.1-flash", "DeepSeek-V4.1-Flash", 1000000, 64000, "极低"),
    # GLM 系列
    ("glm-5.2",             "GLM-5.2",             1000000, 64000, "适中"),
    ("glm-5.3",             "GLM-5.3",             1000000, 64000, "适中"),
    ("glm-5.3-flash",       "GLM-5.3-Flash",       1000000, 64000, "极低"),
    ("glm-5.4",             "GLM-5.4",             1000000, 64000, "适中"),
    # MiniMax / Step / Ling / Kimi
    ("minimax-m4",          "MiniMax-M4",          1000000, 64000, "较低"),
    ("minimax-m3.1-flash",  "MiniMax-M3.1-Flash",  1000000, 64000, "较低"),
    ("step-5",              "Step-5",               200000, 64000, "较低"),
    ("ling-3.1-flash",      "Ling-3.1-Flash",       200000, 64000, "极低"),
    ("kimi-k3.1-pro",       "Kimi-K3.1-Pro",        200000, 64000, "适中"),
]


def _live_info() -> dict:
    """检测千问客户端的真实模型配置（catalog 日志），失败返回空 dict。

    2026-12-14 起配置模型优先用客户端真实值：ctx 取 context_config 默认档、
    名称/倍率/免费/视觉/推理都对齐客户端。检测不到才回退下面的 MODELS 常量。
    """
    try:
        import qwenwork_modelinfo as MI
        return MI.read() or {}
    except Exception:
        return {}


def build_models(selected=None, ctx=0, out=0) -> dict:
    """selected 为空 = 全部模型；ctx/out 为 0 时用每个模型的真实值。

    真实值优先来自客户端检测（qwenwork_modelinfo），拿不到才用 MODELS 常量。
    """
    picked = set(selected or [])
    live = _live_info()
    models = {}
    for mid, name, real_ctx, real_out, _cost in MODELS:
        if picked and mid not in picked:
            continue
        li = live.get(mid) or {}
        # 客户端检测到的值优先；缺的字段逐项回退到常量表
        use_name = str(li.get("name") or name)
        use_ctx = int(ctx or li.get("ctx") or real_ctx)
        use_out = int(out or real_out)
        use_vision = bool(li.get("vision")) if li else True
        models[mid] = {
            "name": use_name,
            "tool_call": True,
            # attachment/reasoning：有客户端检测值就用它，否则保持旧行为
            # （全部带文本/视觉/推理，保证 Cherry 里功能不残缺）。
            "attachment": use_vision if li else True,
            "reasoning": bool(li.get("reasoning")) if li else True,
            # 档位必须显式给：不给的话 Cherry 显示的档位是残缺的。
            # 注意 none 一定要在，否则用户没法把思考关掉（标准模式关思考才免费）。
            "variants": {"none": {}, "low": {}, "medium": {}, "high": {},
                         "xhigh": {}, "max": {}},
            "limit": {"context": use_ctx,
                      "output": use_out},
        }
    return models


def build_provider(port: int, account: str = "", selected=None,
                   ctx: int = 0, out: int = 0) -> dict:
    name = ("千问办公 · %s" % account) if account else "千问办公"
    return {
        "npm": "@ai-sdk/openai-compatible",
        "name": name,
        "options": {
            "baseURL": "http://127.0.0.1:%d/v1" % port,
            # 中转据此选账号 + 决定破甲档位（与 WorkBuddy 的 acct 约定一致）
            "apiKey": ("acct" + account) if account else "qwqwork-local",
        },
        "models": build_models(selected, ctx, out),
    }


def account_names() -> list:
    """返回 [(英文别名, 显示名)] —— 别名用于 HTTP 头，显示名给人看。"""
    try:
        import qwenwork_accounts as ACC
        out = []
        for a in ACC.list_accounts_light():
            alias = a.get("alias") or a.get("name")
            if alias:
                out.append((alias, a.get("name") or alias))
        return out
    except Exception:
        return []


def _cherry():
    """取 Cherry Studio 同步引擎（找不到返回 None）。"""
    try:
        here = HERE
        cands = [os.path.join(os.path.dirname(os.path.dirname(here)), "hub",
                              "cherry_sync.py"),
                 os.path.join(os.path.dirname(here), "hub", "cherry_sync.py")]
        import importlib.util
        for c in cands:
            if os.path.isfile(c):
                if "_cherry_sync" in sys.modules:
                    return sys.modules["_cherry_sync"]
                spec = importlib.util.spec_from_file_location("_cherry_sync", c)
                mod = importlib.util.module_from_spec(spec)
                sys.modules["_cherry_sync"] = mod
                spec.loader.exec_module(mod)
                return mod
    except Exception:
        pass
    return None


def cherry_dir() -> str:
    """Cherry Studio 数据目录（模型与配置的落点）。"""
    cs = _cherry()
    if cs is not None:
        try:
            return cs.data_dir()
        except Exception:
            pass
    appdata = os.environ.get("APPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Roaming")
    return os.path.join(appdata, "CherryStudio", "Data")


def load_cfg() -> dict:
    """从 Cherry Studio 回读本工具写过的 provider。

    「配置模型」窗口靠它显示哪些模型已勾选。落点统一到 Cherry 之后，
    opencode.json 既不读也不写；库不可用时返回空结构，界面照常打开。
    """
    cs = _cherry()
    if cs is None or not cs.available():
        return {"$schema": "https://opencode.ai/config.json", "provider": {}}
    try:
        back = cs.read_back("qw", PORT)
    except Exception:
        back = {}
    return {"$schema": "https://opencode.ai/config.json", "provider": back}


# 「配置模型」上次保存的选择。库里的 provider 是结果，这份是“用户意图”，
# 账号增删后由 sync watch 拿它把新账号补齐，不至于把用户的选择冲掉。
STATE_PATH = os.path.join(HERE, "accounts", "cherry_models.json")


def load_selection() -> dict:
    try:
        d = json.load(open(STATE_PATH, encoding="utf-8"))
        if isinstance(d, dict):
            return {"models": [str(m) for m in (d.get("models") or []) if str(m)],
                    "ctx": int(d.get("ctx") or 0),
                    "output": int(d.get("output") or 0)}
    except Exception:
        pass
    return {"models": [], "ctx": 0, "output": 0}


def save_selection(models, ctx: int, output: int) -> None:
    try:
        os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"models": [str(m) for m in (models or [])],
                       "ctx": int(ctx or 0), "output": int(output or 0)},
                      f, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE_PATH)
    except Exception:
        pass


def build_plans(port: int = 8470, selected=None, ctx: int = 0, out: int = 0) -> dict:
    """按当前账号表生成 provider 计划（一账号一个 qw_*）。"""
    plans = {}
    names = account_names()
    if names:
        for alias, display in names:
            p = build_provider(port, alias, selected, ctx, out)
            p["name"] = "千问办公 · %s" % display
            plans[ACCOUNT_PREFIX + alias] = p
    else:
        plans[DEFAULT_PROVIDER] = build_provider(port, "", selected, ctx, out)
    return plans


def install_all(port: int = 8470) -> dict:
    """按上次保存的选择，把当前全部账号重同步进 Cherry Studio。

    账号增删（登录新号 / 删号）后由 qwen_sync_watch 自动调用，
    保证 Cherry 里的 qw_* provider 和账号表始终一致。
    """
    cs = _cherry()
    if cs is None or not cs.available():
        return {"skipped": "engine-missing"}
    sel = load_selection()
    plans = build_plans(port, sel["models"], sel["ctx"], sel["output"])
    return cs.sync(plans, kind="qw", port=port)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8470)
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--remove", action="store_true")
    ap.add_argument("--models", default="", help="逗号分隔的模型 id，留空=全部")
    ap.add_argument("--ctx", type=int, default=0,
                    help="统一上下文长度，0=按每个模型的真实值")
    ap.add_argument("--output", type=int, default=0,
                    help="统一最大输出，0=按每个模型的真实值")
    args = ap.parse_args(argv)

    cs = _cherry()
    if cs is None or not cs.available():
        print("找不到 Cherry Studio（数据库或同步引擎缺失），没有可写目标。")
        print("模型落点已统一到 Cherry Studio，不再写 opencode.json。")
        return 1

    if args.remove:
        if args.dry:
            print("将删除本工具在 CherryStudio 里写入的全部 provider")
            return 0
        n = cs.remove_kind("qw", args.port)
        print("已从 CherryStudio 移除 %d 个 provider" % n)
        return 0

    valid = [m for m, _, _, _, _ in MODELS]
    picked = [m.strip() for m in (args.models or "").split(",") if m.strip()]
    unknown = [m for m in picked if m not in valid]
    if unknown:
        print("忽略未知模型:", ", ".join(unknown))
    picked = [m for m in picked if m in valid]
    if not picked:
        print("未指定模型 → 写入全部 %d 个" % len(valid))

    names = account_names()
    plans = build_plans(args.port, picked, args.ctx, args.output)

    print("目标配置: CherryStudio（%s）" % cs.db_path())
    print("中转地址: http://127.0.0.1:%d/v1" % args.port)
    print("模型数  : %d 个（%s）"
          % (len(picked) if picked else len(valid),
             ("统一 上下文 %d / 输出 %d" % (args.ctx, args.output))
             if (args.ctx or args.output) else "按每个模型的真实上下文/输出"))
    print("账号    : %s" % (", ".join("%s(%s)" % (d, a) for a, d in names)
                            if names else "（未绑定，用默认 provider）"))
    print("provider: %s" % ", ".join(sorted(plans)))

    if args.dry:
        print("\n=== 将要写入（片段）===")
        first = sorted(plans)[0]
        print(json.dumps({first: plans[first]}, ensure_ascii=False,
                         indent=2)[:1600])
        return 0

    r = cs.sync(plans, kind="qw", port=args.port)
    if r.get("skipped"):
        print("\n写入 CherryStudio 失败：%s" % r["skipped"])
        return 1
    n = sum(int(d.get("models") or 0)
            for d in (r.get("providers") or {}).values()
            if isinstance(d, dict))
    # 记住这次的选择，「配置模型」窗口下次打开、以及账号增删后的自动补齐都用它
    save_selection(picked, args.ctx, args.output)
    print("\n已写入 CherryStudio：%d 个 provider / %d 个模型" % (len(plans), n))
    for alias, display in names:
        print("  千问办公 · %-12s （固定用 %s，破甲按账号生效）"
              % (display, alias))
    return 0


POOL_PROVIDER = "qwen_pool"
POOL_MODEL_PREFIX = "轮询模型_"


def _pool_plan(models: list, port: int) -> dict:
    ms = {}
    limits = {m[0]: (m[2], m[3]) for m in MODELS}
    for m in models:
        ctx, out = limits.get(m, (960000, 128000))
        ms[POOL_MODEL_PREFIX + m] = {
            "name": POOL_MODEL_PREFIX + m,
            "tool_call": True,
            "attachment": True,
            "reasoning": True,
            "limit": {"context": ctx, "output": out},
        }
    return {
        "npm": "@ai-sdk/openai-compatible",
        "name": "千问办公 轮询",
        "options": {"baseURL": "http://127.0.0.1:%d/v1" % port,
                    "apiKey": "<REDACTED>"},
        "models": ms,
    }


def sync_pool(pool_cfg: dict | None = None, port: int = 8470) -> int:
    """把「轮询模型_xxx」写进 Cherry Studio（provider: qwen_pool）。

    选中这些模型时，中转会自动在账号池里遍历。没配轮询就把这个 provider
    删掉——只删 qwen_pool，绝不碰按账号的 qw_*（旧实现会 remove_kind
    把千问整类清空，那是个真 bug）。
    """
    cs = _cherry()
    if cs is None or not cs.available():
        return 0
    if pool_cfg is None:
        try:
            import qwenwork_pool as P
            pool_cfg = P.load_config()
        except Exception:
            return 0
    models = [str(m) for m in (pool_cfg.get("models") or []) if str(m)]
    if not models:
        return cs.remove_provider(POOL_PROVIDER, "qw", port)
    cs.sync({POOL_PROVIDER: _pool_plan(models, port)}, kind="qw", port=port)
    return 1


# 兼容旧名字（qwen_pool_ui 之前调的就是它）
sync_pool_to_opencode = sync_pool


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
