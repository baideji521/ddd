import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import path from "node:path";

const src = readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)),
  "../mcp-bridge/index.js"), "utf8");

// 静态解析 TOOLS 表的工具名（不真启动 MCP）
const toolsBlock = src.slice(src.indexOf("const TOOLS = ["), src.indexOf("for (const [name, description"));
const names = [...toolsBlock.matchAll(/^\s{2}\["([a-z_]+)",/gm)].map((m) => m[1]);

test("默认工具数 <=18（含条件 evaluate）", () => {
  assert.ok(names.length >= 15, `工具太少: ${names}`);
  assert.ok(names.length + 1 <= 18, `默认 ${names.length}+evaluate 超过 18: ${names}`);
});

test("关键工具齐全", () => {
  for (const n of ["browsers", "tabs", "goto", "snapshot", "click", "type", "press",
    "scroll", "select", "upload", "wait", "inspect", "pending", "task", "ai_chat", "block", "admin"]) {
    assert.ok(names.includes(n), `缺工具 ${n}`);
  }
});

test("旧名默认不注册，只在 ABH_LEGACY_TOOLS=1 时别名", () => {
  for (const old of ["open", "screenshot", "set_file", "wait_for", "page_text",
    "task_start", "pending_resolve", "reload_extension"]) {
    assert.ok(!names.includes(old), `旧名 ${old} 不应在默认工具面`);
  }
  assert.match(src, /ABH_LEGACY_TOOLS === "1"/);
});

test("cdp 原始工具不进工具面（默认与旧名都不注册）", () => {
  assert.ok(!names.includes("cdp"));
  assert.match(src, /old === "cdp"\) continue/);
});

test("合并分发映射齐全（bridge command 语义保留）", () => {
  for (const frag of ['run("open"', 'run("screenshot"', 'run("set_file"',
    'wait_for', 'wait_event', 'wait_ready', 'page_text', 'console_network',
    'blocked_info', 'lock_status', 'chat_state', 'pending_resolve',
    'task_start', 'send_prompt', 'read_answer', 'reload_extension',
    'cancel_download', 'evaluate_config']) {
    assert.ok(src.includes(frag), `缺分发 ${frag}`);
  }
});

test("evaluate 条件注册保持", () => {
  assert.match(src, /ABH_ENABLE_EVALUATE === "1"/);
  assert.match(src, /REGISTRY\.has\("evaluate"\)/);
});
