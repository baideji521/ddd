import { test } from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {
  TaskStore, summarizeStep, trimSteps, validateTaskUse, MAX_STEPS, newTaskId,
} from "../mcp-bridge/tasks.js";

function tmpFile() {
  return path.join(fs.mkdtempSync(path.join(os.tmpdir(), "abh-tasks-")), "sessions.json");
}

test("create: 新任务 active + 落盘；同一标签不允许第二个 active 任务", () => {
  const file = tmpFile();
  const s = new TaskStore({ file });
  const a = s.create({ browserId: "port-17601", port: 17601, tabId: 7, goal: "登录看看" });
  assert.equal(a.ok, true);
  assert.equal(a.task.status, "active");
  assert.ok(fs.existsSync(file));
  const b = s.create({ browserId: "port-17601", tabId: 7, goal: "再开一个" });
  assert.equal(b.ok, false);
  assert.match(b.error, /已有进行中的任务/);
});

test("validateTaskUse: 错浏览器 / 错标签被拒；同标签通过", () => {
  const s = new TaskStore({ file: tmpFile() });
  const { task } = s.create({ browserId: "port-17601", tabId: 7 });
  assert.equal(validateTaskUse(task, { browserId: "port-17601", tabId: 7 }), null);
  assert.match(validateTaskUse(task, { browserId: "port-17602" }), /不是 port-17602/);
  assert.match(validateTaskUse(task, { tabId: 9 }), /锁定在标签 7/);
});

test("validateTaskUse: completed/abandoned/failed 不能再操作", () => {
  const s = new TaskStore({ file: tmpFile() });
  const { task } = s.create({ browserId: "b", tabId: 1 });
  s.complete(task.taskId, { result: "做完了" });
  assert.match(validateTaskUse(s.get(task.taskId), { browserId: "b", tabId: 1 }), /已完成/);
});

test("stepLog: 只留最近 50 条，且不存正文/输入内容", () => {
  const s = new TaskStore({ file: tmpFile() });
  const { task } = s.create({ browserId: "b", tabId: 1 });
  for (let i = 0; i < 60; i += 1) s.addStep(task.taskId, { tool: "click", ok: true, url: "https://x/" + i, title: "t" });
  const log = s.get(task.taskId).stepLog;
  assert.equal(log.length, MAX_STEPS);
  assert.equal(log[log.length - 1].url, "https://x/59");
  const one = summarizeStep({ tool: "type", ok: true, url: "https://x/", title: "t" });
  assert.equal(Object.keys(one).sort().join(","), "ok,title,tool,ts,url");
  assert.equal(trimSteps(new Array(80).fill({})).length, MAX_STEPS);
});

test("noteSnapshot: 只存 generation/tabId/url/takenAt（不存节点与 ref 表）", () => {
  const s = new TaskStore({ file: tmpFile() });
  const { task } = s.create({ browserId: "b", tabId: 3 });
  s.noteSnapshot(task.taskId, { generation: 12, tabId: 3, url: "https://x/a", takenAt: 111 });
  const ls = s.get(task.taskId).lastSnapshot;
  assert.deepEqual(Object.keys(ls).sort(), ["generation", "tabId", "takenAt", "url"]);
  assert.equal(ls.generation, 12);
});

test("ask / resume / complete: waiting_user 会存问题，resume 清掉并回 active", () => {
  const s = new TaskStore({ file: tmpFile() });
  const { task } = s.create({ browserId: "b", tabId: 1 });
  s.ask(task.taskId, { type: "confirm", prompt: "要点提交吗？" });
  const waiting = s.get(task.taskId);
  assert.equal(waiting.status, "waiting_user");
  assert.equal(waiting.pendingQuestion.prompt, "要点提交吗？");
  const r = s.resume(task.taskId, "点吧");
  assert.equal(r.ok, true);
  assert.equal(r.wasWaiting, true);
  assert.equal(s.get(task.taskId).status, "active");
  assert.equal(s.get(task.taskId).pendingQuestion, null);
  const c = s.complete(task.taskId, { result: "done" });
  assert.equal(c.task.status, "completed");
});

test("重启（重新 load）后 active/waiting_user 被标 interrupted；文件能读回", () => {
  const file = tmpFile();
  const s1 = new TaskStore({ file });
  const { task } = s1.create({ browserId: "b", tabId: 1 });
  s1.addStep(task.taskId, { tool: "snapshot", ok: true });
  const s2 = new TaskStore({ file });
  const t2 = s2.get(task.taskId);
  assert.ok(t2, "应该能读回上次的任务");
  assert.equal(t2.status, "interrupted");
  assert.equal(t2.stepLog.length, 1);
  const r = s2.resume(task.taskId, "");
  assert.equal(s2.get(task.taskId).status, "active");
  assert.equal(r.ok, true);
});

test("sweep: 超过 TTL 的会话被清掉", () => {
  let now = 1_000_000;
  const file = tmpFile();
  const s = new TaskStore({ file, now: () => now });
  const { task } = s.create({ browserId: "b", tabId: 1 });
  now += 25 * 60 * 60 * 1000;
  s.sweep();
  assert.equal(s.get(task.taskId), null);
});

test("newTaskId 不重复", () => {
  const ids = new Set();
  for (let i = 0; i < 200; i += 1) ids.add(newTaskId(12345));
  assert.equal(ids.size, 200);
});
