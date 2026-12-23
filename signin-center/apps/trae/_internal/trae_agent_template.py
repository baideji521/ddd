# -*- coding: utf-8 -*-
"""从抓包真实请求导出完整字段模板，供客户端复用。

为什么需要它：
  精简字段虽然能通过校验，但上游会按「异常请求」限流（4011）。
  用真实客户端的完整字段（40 个，含 112 工具 / 52 skill）才正常。

模板来源：抓包解密的 create_agent_task 请求，去掉了个人内容，
只保留结构性字段；每次请求时替换 user/device/session/token/任务文本。
"""
from __future__ import annotations

import json
import pathlib
import sys

HERE = (pathlib.Path(sys.executable).resolve().parent / "_internal"
        if getattr(sys, "frozen", False)
        else pathlib.Path(__file__).resolve().parent)
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(HERE))

def _find_template() -> pathlib.Path:
    """多路径找 agent_template.json。

    要兼容：
      源码运行   -> 项目根/accounts/
      PyInstaller-> <exe目录>/_pyi/accounts/（contents_directory='_pyi'）
      旧布局     -> <exe目录>/accounts/
    """
    if getattr(sys, "frozen", False):
        base = pathlib.Path(sys.executable).resolve().parent
        cands = [base / "_pyi" / "accounts" / "agent_template.json",
                 base / "accounts" / "agent_template.json",
                 base / "_internal" / "accounts" / "agent_template.json"]
    else:
        cands = [HERE.parent / "accounts" / "agent_template.json",
                 HERE / "accounts" / "agent_template.json"]
    for p in cands:
        try:
            if p.exists():
                return p
        except Exception:
            continue
    return cands[0]


TEMPLATE_PATH = _find_template()

# 官方 SOLO agent 的完整工具清单（112 个，来自真实请求）
FULL_TOOL_LIST = [
    "ApplyPatch", "AskUserQuestion", "CheckCommandStatus", "CreateTask",
    "DeleteFile", "Edit", "EnterPlanMode", "Exec", "ExternalMemory",
    "GenerateImage", "GenerateVideo", "GetDiagnostics", "Glob", "Grep", "LS",
    "ListMcpResourceTemplates", "ListMcpResources", "ListTask", "MultiEdit",
    "NotebookEdit", "NotifyUser", "OpenPreview", "PureShowWidget", "Read",
    "ReadMcpResource", "ReplyUser", "RequestAuthorization", "RunCommand",
    "Schedule", "SearchReplace", "SendMessage", "Shell", "Skill",
    "StopCommand", "TaskCreate", "TaskGet", "TaskList", "TaskUpdate",
    "TodoWrite", "ViewFiles", "WebFetch", "WebSearch", "Write",
    "assistant_profile", "browser_click", "browser_connect_plugin",
    "browser_console_messages", "browser_drag", "browser_evaluate",
    "browser_fill", "browser_fill_form", "browser_get_attribute",
    "browser_get_bounding_box", "browser_get_input_value",
    "browser_handle_dialog", "browser_highlight", "browser_hover",
    "browser_is_checked", "browser_is_enabled", "browser_is_visible",
    "browser_lock", "browser_navigate", "browser_navigate_back",
    "browser_network_requests", "browser_press_key", "browser_repl",
    "browser_repl_reset", "browser_run_code", "browser_scroll",
    "browser_search", "browser_select_option", "browser_setup_builtin",
    "browser_setup_plugin", "browser_snapshot", "browser_tabs",
    "browser_take_screenshot", "browser_type", "browser_unlock",
    "browser_upload_file", "browser_wait_for",
    "browser_waiting_for_user_interaction", "create_goal",
    "create_session", "exec_command", "exec_tools", "finish", "fork_session",
    "get_goal", "list_archived_sessions", "list_assistant_resources",
    "list_machines", "list_projects", "list_sessions",
    "load_workspace_dependencies", "mcp_list_tools", "navigate_to_trae_page",
    "open_in_trae", "read_session", "read_session_terminal",
    "request_user_input", "request_user_input_async", "run_mcp",
    "send_message_to_session", "set_session_archived", "set_session_title",
    "show_diff", "show_diff_fc", "update_goal", "update_plan", "view_image",
    "wait_sessions", "write_stdin",
]

# extra_config 的完整默认值（真实请求里的 9 个字段）
DEFAULT_EXTRA_CONFIG = {
    "disable_parallel_agent": False,
    "enable_todo_list": True,
    "enable_core_memory": False,
    "enable_init_command_user_config": True,
    "enable_chat_memory_user_config": True,
    "enable_cloud_memory_client_config": True,
    "disable_exit_plan_mode_tool": False,
    "hooks_configured": False,
    "enable_ask_user_question_tool_user_config": True,
}


def load_template() -> dict:
    """读完整模板；没有就返回空 dict（调用方走内置精简结构）。"""
    try:
        d = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
        if isinstance(d, dict) and d.get("available_tool_list"):
            return d
    except Exception:
        pass
    return {}


def save_template(doc: dict) -> bool:
    try:
        TEMPLATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        TEMPLATE_PATH.write_text(
            json.dumps(doc, ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8")
        return True
    except Exception:
        return False


if __name__ == "__main__":
    t = load_template()
    print("模板:", TEMPLATE_PATH)
    print("字段数:", len(t))
    print("工具数:", len(t.get("available_tool_list") or []))
    print("skill 数:", len(t.get("skill_list") or []))
