# -*- coding: utf-8 -*-
"""WorkBuddy 6 账号任务调度器 —— 完全脱离桌面客户端，直接走 agent CLI + 服务端接口。

原理（已实测）：
  1. 用 WorkBuddy 自带 Electron 运行时解密 accounts/*.info 里的令牌（复用 signin.py 的
     AUTH_HELPER，不弹窗、不启动 GUI、不切换客户端登录态）；
  2. 把令牌通过 CODEBUDDY_AUTH_TOKEN 注给内置 CodeBuddy CLI（lite-wb 打包版），
     CLI 直接和 copilot.tencent.com 通信，跑完一个任务返回结果；
  3. 每个账号一套独立 CODEBUDDY_CONFIG_DIR / 工作目录，互不串会话。

模型策略（按用户指定）：
  - 先用不花钱的模型 hy4-flash（0.00x）；
  - 免费额度用完 / 被拒 / 报额度类错误，自动切到最便宜的 deepseek-v4.1-flash（0.11x），
    并把该账号标记为「今日免费已用尽」，当天不再浪费免费请求。

用法：
  python wb.py accounts
  python wb.py run "把这三段文案合成一条短视频脚本" --account 8310
  python wb.py run "任务..." --account all --concurrency 3
  python wb.py run "任务..." --account all --policy cheap     # 跳过免费模型
  python wb.py run - --account 8310 < task.txt               # 从 stdin 读任务
"""
import argparse
import importlib.util
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)              # 项目根：...\apps\work（以前写死成 D:\WorkBuddy签到v18）
SIGNIN_DIR = os.environ.get("WB_SIGNIN_DIR", os.path.join(ROOT, "_internal"))
ACCOUNTS_DIR = os.environ.get("WORKBUDDY_ACCOUNTS_DIR", os.path.join(ROOT, "accounts"))
CLI_DIR = os.environ.get(
    "WB_CLI_DIR",
    r"D:\WorkBuddy\versions\5.12.3\resources\app.asar.unpacked\cli",
)
NODE_EXE = os.environ.get(
    "WB_NODE_EXE",
    r"C:\Users\Administrator\.workbuddy\binaries\node\versions\22.23.4-6\node.exe",
)
STATE_DIR = os.path.join(HERE, "state")
RUNS_DIR = os.path.join(HERE, "runs")
WORKSPACE_DIR = os.path.join(HERE, "workspace")

FREE_MODEL = os.environ.get("WB_FREE_MODEL", "hy4-flash")
CHEAP_MODEL = os.environ.get("WB_CHEAP_MODEL", "deepseek-v4.1-flash")
DEFAULT_TIMEOUT = int(os.environ.get("WB_TIMEOUT", "1800"))

# ---- 省 token 的三档工具配置（实测数据见 README）----
# 默认全量工具：单次请求 ~12.2k 输入 token（内置 agent 系统提示 + 全部工具 schema 每次都要重发）。
# 纯文本任务把工具全关 + 自带精简系统提示，实测掉到 ~2.5k，省 80%。
BARE_SYSTEM_PROMPT = (
    "你是文本助手。直接给出结果本身，不要解释过程，不要复述要求。"
    "需要输出文件时，用代码块给出完整内容。"
)
AGENT_SYSTEM_PROMPT = (
    "你是运行在用户本机的编码助手，用工具实际动手改文件、跑命令，不要只描述。"
    "任务做完给一句结论，不要长篇复述过程。"
)
PROFILES = {
    # 纯文本：写作、改写、问答、翻译、分析 —— 不需要碰文件
    "text": ["--tools", "", "--system-prompt", BARE_SYSTEM_PROMPT],
    # 轻量：需要读写工作目录里的文件
    "lite": ["--tools", "Read,Write,Edit,Glob,Grep,Bash,LS",
             "--system-prompt", AGENT_SYSTEM_PROMPT],
    # 全量：完整 agent 能力（默认）
    "full": [],
}

# 额度类失败：模型不允许 / 额度不足 / 余额不足 —— 这类才算「今天用完了」
QUOTA_PATTERN = re.compile(
    r"not allowed for user type|insufficient|quota|credit|balance|"
    r"free.*(used|exhaust)|额度|余额|免费.*(用完|用尽)",
    re.IGNORECASE,
)
# 临时性失败：限流、超时、断网 —— 不能因此把账号停一天
TRANSIENT_PATTERN = re.compile(
    r"rate.?limit|too many requests|timeout|ETIMEDOUT|ECONNRESET|ECONNREFUSED|"
    r"ENOTFOUND|EAI_AGAIN|socket hang up|network",
    re.IGNORECASE,
)


# --------------------------------------------------------------------------
# signin.py 加载（避免 _internal 里的 3.13 DLL 干扰 3.12 解释器）
# --------------------------------------------------------------------------
def load_signin():
    path = os.path.join(SIGNIN_DIR, "signin.py")
    spec = importlib.util.spec_from_file_location("wb_signin", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wb_signin"] = mod
    spec.loader.exec_module(mod)
    os.environ["WORKBUDDY_ACCOUNTS_DIR"] = ACCOUNTS_DIR
    return mod


signin = load_signin()


# --------------------------------------------------------------------------
# 账号与状态
# --------------------------------------------------------------------------
def _state_path(name):
    return os.path.join(STATE_DIR, "account-%s.json" % name)


def _load_state(name):
    try:
        with open(_state_path(name), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_state(name, state):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = _state_path(name) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, _state_path(name))


def today():
    return time.strftime("%Y-%m-%d")


def free_available(name):
    st = _load_state(name)
    return not (st.get("free_exhausted_on") == today())


def mark_free_exhausted(name, reason):
    st = _load_state(name)
    st["free_exhausted_on"] = today()
    st["free_reason"] = reason[:300]
    st["free_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    _save_state(name, st)


def disabled_today(name):
    """付费兜底模型也额度用尽 → 当天不再使用这个账号。"""
    st = _load_state(name)
    return st.get("disabled_on") == today()


def mark_disabled(name, reason):
    st = _load_state(name)
    st["disabled_on"] = today()
    st["disabled_reason"] = reason[:300]
    st["disabled_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    _save_state(name, st)


def reset_account(name):
    path = _state_path(name)
    if os.path.exists(path):
        os.remove(path)
        return True
    return False


def classify_failure(blob):
    if TRANSIENT_PATTERN.search(blob):
        return "transient"
    if QUOTA_PATTERN.search(blob):
        return "quota"
    return "other"


def account_names():
    reg = signin.load_registry()
    return [a.get("name") for a in (reg.get("accounts") or []) if a.get("name")]


def get_token(name):
    """解密该账号令牌（明文只留在内存/env，不落盘）。"""
    entry = signin.find_account(name)
    session = signin.load_session_retry(signin.credential_path(entry))
    resolved = signin.resolve_session(session)
    return resolved["auth"]["accessToken"], (resolved.get("account") or {})


# --------------------------------------------------------------------------
# 调 CLI 跑一个任务
# --------------------------------------------------------------------------
def _clean_env():
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("NODE_", "ELECTRON_", "WORKBUDDY_"))
           and k not in ("CODEBUDDY_AUTH_TOKEN", "CODEBUDDY_CONFIG_DIR",
                         "CODEBUDDY_FORCE_LITE_WB_BUNDLE", "CODEBUDDY_AUTH_SNAPSHOT_PATH")}
    env["CODEBUDDY_FORCE_LITE_WB_BUNDLE"] = "1"
    # 机器上残留的代理（127.0.0.1:19000 关掉就全挂）默认不走
    if os.environ.get("WB_ALLOW_PROXY") != "1":
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                  "http_proxy", "https_proxy", "all_proxy"):
            env.pop(k, None)
    return env


def _cli_command(prompt, model, workspace, extra):
    cmd = [NODE_EXE, os.path.join(CLI_DIR, "bin", "codebuddy"),
           "-p", prompt, "--model", model, "--output-format", "json",
           "--dangerously-skip-permissions"]
    if extra:
        cmd.extend(extra)
    return cmd


def _parse_cli_json(stdout):
    """CLI 的 json 输出是一个数组，最后一条是最终结果。"""
    text = stdout.strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        # 偶尔混入日志行，抓最后一个 JSON 对象数组
        m = re.search(r"(\[\s*\{.*\}\s*\])\s*$", text, re.S)
        if not m:
            return {"raw": text[-4000:]}
        try:
            data = json.loads(m.group(1))
        except ValueError:
            return {"raw": text[-4000:]}
    if isinstance(data, list) and data:
        return data[-1] if isinstance(data[-1], dict) else {"raw": data}
    return data if isinstance(data, dict) else {"raw": data}


def run_once(name, prompt, model, workspace, extra=None, timeout=None):
    token, account = get_token(name)
    cfg = os.path.join(STATE_DIR, "cli-%s" % name)
    os.makedirs(cfg, exist_ok=True)
    os.makedirs(workspace, exist_ok=True)
    env = _clean_env()
    env["CODEBUDDY_AUTH_TOKEN"] = token
    env["CODEBUDDY_CONFIG_DIR"] = cfg
    env["CODEBUDDY_CODE_ENABLE_TELEMETRY"] = "0"
    started = time.time()
    try:
        proc = subprocess.run(
            _cli_command(prompt, model, workspace, extra),
            cwd=workspace, env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=timeout or DEFAULT_TIMEOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = _parse_cli_json(proc.stdout)
        text = out.get("result")
        if not isinstance(text, str):
            text = out.get("raw") or proc.stdout[-4000:]
        err = (proc.stderr or "").strip()
        return {
            "ok": proc.returncode == 0 and bool(text) and not out.get("is_error"),
            "exit": proc.returncode,
            "model": model,
            "text": text or "",
            "stderr": err[-4000:],
            "usage": out.get("usage") or {},
            "num_turns": out.get("num_turns"),
            "session_id": out.get("session_id"),
            "duration_ms": int((time.time() - started) * 1000),
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "exit": -1, "model": model, "text": "",
                "stderr": "timeout after %ss" % (timeout or DEFAULT_TIMEOUT),
                "duration_ms": int((time.time() - started) * 1000)}


def run_task(name, prompt, policy="auto", workspace=None, extra=None, timeout=None,
             force=False, profile="full"):
    workspace = workspace or os.path.join(WORKSPACE_DIR, name)
    if extra is None:
        extra = PROFILES.get(profile, [])
    if not force and disabled_today(name):
        log("账号 %s 今天已停用（免费+兜底模型都额度用尽），跳过" % name)
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "account": name, "policy": policy,
            "prompt": prompt, "attempts": [], "final_model": None, "ok": False,
            "skipped": True, "reason": "account_disabled_today", "text": "",
            "stderr": "该账号今天的免费额度和 %s 额度都已用尽，按规则今天不再使用" % CHEAP_MODEL,
            "usage": {}, "duration_ms": 0, "workspace": workspace,
        }
        save_record(record)
        return record

    attempts = []
    models = []
    if policy in ("auto", "free") and free_available(name):
        models.append(FREE_MODEL)
    if policy in ("auto", "cheap") or not models:
        models.append(CHEAP_MODEL)
    if policy == "free" and FREE_MODEL not in models:
        models.append(FREE_MODEL)

    result = None
    for model in models:
        result = run_once(name, prompt, model, workspace, extra, timeout)
        attempts.append({"model": model, "ok": result["ok"],
                         "exit": result["exit"], "stderr": result["stderr"][-500:]})
        if result["ok"]:
            break
        blob = (result.get("stderr") or "") + " " + (result.get("text") or "")
        kind = classify_failure(blob)
        if model == FREE_MODEL:
            if kind == "quota":
                mark_free_exhausted(name, blob)
                log("账号 %s 免费模型额度已用尽，今天改走 %s" % (name, CHEAP_MODEL))
            elif kind == "transient":
                log("账号 %s 免费模型临时失败（限流/网络），本次降级但不停用" % name)
            else:
                mark_free_exhausted(name, blob or "free model failed")
                log("账号 %s 免费模型不可用（%s），今天改走 %s" % (name, kind, CHEAP_MODEL))
            continue
        # 兜底模型也失败
        if kind == "quota":
            mark_disabled(name, blob)
            log("账号 %s 的 %s 额度也用尽，今天停用该账号" % (name, CHEAP_MODEL))
        elif kind == "transient":
            log("账号 %s 兜底模型临时失败（限流/网络），账号仍可用" % name)
        break

    record = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "account": name,
        "policy": policy,
        "profile": profile,
        "prompt": prompt,
        "attempts": attempts,
        "final_model": result["model"] if result else None,
        "ok": bool(result and result["ok"]),
        "text": result["text"] if result else "",
        "stderr": result["stderr"] if result else "",
        "usage": result["usage"] if result else {},
        "duration_ms": result["duration_ms"] if result else 0,
        "workspace": workspace,
        "disabled_today": disabled_today(name),
    }
    save_record(record)
    return record


# --------------------------------------------------------------------------
# 记录
# --------------------------------------------------------------------------
_log_lock = threading.Lock()


def log(msg):
    line = "[%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    with _log_lock:
        os.makedirs(RUNS_DIR, exist_ok=True)
        with open(os.path.join(RUNS_DIR, "dispatch.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    print(line, flush=True)


def save_record(record):
    os.makedirs(RUNS_DIR, exist_ok=True)
    rid = "%s-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), record["account"], uuid.uuid4().hex[:6])
    with open(os.path.join(RUNS_DIR, rid + ".json"), "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    record["_file"] = rid


# --------------------------------------------------------------------------
# 命令
# --------------------------------------------------------------------------
def cmd_accounts(_args):
    reg = signin.load_registry()
    rows = []
    for a in reg.get("accounts") or []:
        name = a.get("name")
        rows.append({
            "account": name,
            "uid": (a.get("uid") or "")[:8],
            "active": a.get("name") == reg.get("active"),
            "free_available_today": free_available(name),
            "disabled_today": disabled_today(name),
            "free_model": FREE_MODEL,
            "fallback_model": CHEAP_MODEL,
        })
    print(json.dumps({"count": len(rows), "accounts": rows}, ensure_ascii=False, indent=2))
    return 0


def cmd_reset(args):
    names = account_names() if args.account == "all" else [
        n.strip() for n in args.account.split(",") if n.strip()]
    done = [n for n in names if reset_account(n)]
    print(json.dumps({"reset": done, "accounts": names}, ensure_ascii=False, indent=2))
    return 0


def cmd_run(args):
    if args.account == "all":
        names = account_names()
        if not args.force:
            skipped = [n for n in names if disabled_today(n)]
            names = [n for n in names if n not in skipped]
            if skipped:
                log("今天已停用的账号（免费+兜底额度都用尽）：%s" % "、".join(skipped))
        if not names:
            print(json.dumps({"error": "所有账号今天都已停用，等明天再说",
                              "hint": "确需强跑用 --force"}, ensure_ascii=False))
            return 2
    else:
        names = [n.strip() for n in args.account.split(",") if n.strip()]
        for n in names:
            signin.find_account(n)  # 提前校验
    prompt = sys.stdin.read() if args.prompt == "-" else args.prompt
    if not prompt.strip():
        print(json.dumps({"error": "empty prompt"}, ensure_ascii=False))
        return 2

    results = []
    if args.concurrency <= 1 or len(names) == 1:
        for n in names:
            log("→ 账号 %s 开工（policy=%s）" % (n, args.policy))
            r = run_task(n, prompt, args.policy, args.dir, None, args.timeout,
                         force=args.force, profile=args.profile)
            log("%s 账号 %s %s，用时 %.1fs，模型 %s" % (
                "⏭" if r.get("skipped") else ("✓" if r["ok"] else "✗"), n,
                "跳过（今天已停用）" if r.get("skipped") else ("完成" if r["ok"] else "失败"),
                r["duration_ms"] / 1000.0, r["final_model"]))
            results.append(r)
    else:
        q = queue.Queue()
        for n in names:
            q.put(n)
        out = []
        lock = threading.Lock()

        def worker():
            while True:
                try:
                    n = q.get_nowait()
                except queue.Empty:
                    return
                log("→ 账号 %s 开工" % n)
                r = run_task(n, prompt, args.policy, args.dir, None, args.timeout,
                             force=args.force, profile=args.profile)
                log("%s 账号 %s %s，用时 %.1fs，模型 %s" % (
                    "⏭" if r.get("skipped") else ("✓" if r["ok"] else "✗"), n,
                    "跳过（今天已停用）" if r.get("skipped") else ("完成" if r["ok"] else "失败"),
                    r["duration_ms"] / 1000.0, r["final_model"]))
                with lock:
                    out.append(r)

        threads = [threading.Thread(target=worker, daemon=True)
                   for _ in range(min(args.concurrency, len(names)))]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        results = out

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for r in results:
            print("\n" + "=" * 70)
            print("账号 %s | %s | 模型 %s | %.1fs | %s" % (
                r["account"], "SKIP" if r.get("skipped") else ("OK" if r["ok"] else "FAIL"),
                r["final_model"], r["duration_ms"] / 1000.0, r["_file"]))
            print("-" * 70)
            print(r["text"] or r["stderr"])
    return 0 if any(r["ok"] for r in results) else 1


def main():
    ap = argparse.ArgumentParser(prog="wb", description="WorkBuddy 多账号任务调度（脱离客户端）")
    sub = ap.add_subparsers(dest="cmd")

    a = sub.add_parser("accounts", help="列出 6 个账号与今日免费模型状态")
    a.set_defaults(func=cmd_accounts)

    r = sub.add_parser("run", help="给账号下任务")
    r.add_argument("prompt", help='任务文本；"-" 表示从 stdin 读')
    r.add_argument("--account", "-a", default="all", help="账号名 / 逗号分隔 / all")
    r.add_argument("--policy", choices=["auto", "free", "cheap"], default="auto",
                   help="auto=先免费再最便宜（默认），free=只免费，cheap=直接最便宜")
    r.add_argument("--dir", "-d", default=None, help="任务工作目录")
    r.add_argument("--profile", "-p", choices=["text", "lite", "full"], default="full",
                   help="工具档位：text=纯文本(~2.5k token/次)，lite=读写文件(~7k)，full=全量(~12k)")
    r.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT)
    r.add_argument("--concurrency", "-c", type=int, default=1)
    r.add_argument("--force", action="store_true", help="无视「今天已停用」强制跑")
    r.add_argument("--json", action="store_true")
    r.set_defaults(func=cmd_run)

    rs = sub.add_parser("reset", help="清除账号的「免费用尽/今日停用」标记")
    rs.add_argument("--account", "-a", default="all", help="账号名 / 逗号分隔 / all")
    rs.set_defaults(func=cmd_reset)

    args = ap.parse_args()
    if not getattr(args, "func", None):
        ap.print_help()
        return 0
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
