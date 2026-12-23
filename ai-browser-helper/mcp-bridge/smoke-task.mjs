import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StdioClientTransport } from "@modelcontextprotocol/sdk/client/stdio.js";

const t = new StdioClientTransport({
  command: "C:\\Program Files\\nodejs\\node.exe",
  args: ["D:\\ai-browser-helper\\mcp-bridge\\index.js"],
});
const c = new Client({ name: "smoke-task", version: "1.0.0" });
await c.connect(t);
const T = (r) => (r?.content || []).filter((x) => x.type === "text").map((x) => x.text).join("\n");
const call = (n, a) => c.callTool({ name: n, arguments: a });

const s = JSON.parse(T(await call("task_start", { browserId: "port-17601", tabId: 424242, goal: "smoke" })));
console.log("task_start:", JSON.stringify(s));
const id = s.taskId;
const st = JSON.parse(T(await call("task_status", { taskId: id })));
console.log("status:", st.task.status, "stepLog:", st.task.stepLog.length);

// 错标签：带 taskId 调用 snapshot 应该被 task 校验拒
const bad = JSON.parse(T(await call("snapshot", { taskId: id, tabId: 999 })));
console.log("wrong tab:", JSON.stringify({ ok: bad.ok, error: bad.error, errorCode: bad.errorCode }));

// 同一 taskId 但没传 tabId：不应被 task 校验拦（应走到 bridge 的“无浏览器”错误）
let sameTab = {}; try { sameTab = JSON.parse(T(await call("snapshot", { taskId: id }))); } catch { sameTab = { ok: false, error: T(await call("snapshot", { taskId: id })).slice(0, 60) }; }
console.log("same tab:", JSON.stringify({ ok: sameTab.ok, error: (sameTab.error || "").slice(0, 60), errorCode: sameTab.errorCode || null }).slice(0, 200));

const st2 = JSON.parse(T(await call("task_status", { taskId: id })));
console.log("after call steps:", st2.task.stepLog.length, JSON.stringify(st2.task.stepLog.slice(-1)));

const r = JSON.parse(T(await call("task_resume", { taskId: id, answer: "好" })));
console.log("resume:", JSON.stringify(r));
const done = JSON.parse(T(await call("task_complete", { taskId: id, result: "smoke ok" })));
console.log("complete:", JSON.stringify(done));
let after = {}; try { after = JSON.parse(T(await call("snapshot", { taskId: id, tabId: 424242 }))); } catch { after = { ok: false, error: T(await call("snapshot", { taskId: id, tabId: 424242 })).slice(0, 80) }; }
console.log("after complete rejected:", JSON.stringify({ ok: after.ok, error: after.error }));

await c.close();
process.exit(0);
