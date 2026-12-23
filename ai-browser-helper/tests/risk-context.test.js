import { test } from "node:test";
import assert from "node:assert/strict";

// 上下文危险分级（与 src/cdp/actions.js 的 contextualRisk 一致）
const HIGH_RISK = /付款|支付|购买|下单|提交订单|确认订单|立即购买|立即下单|转账|充值|提现|删除账号|注销|退订|解绑|pay|purchase|delete account|checkout|place order|buy now/i;
const CONFIRM = /发送|提交|发布|转发|删除|移除|清空|重置|退出|发帖|send|submit|publish|delete|remove|clear|reset|logout/i;
const AMOUNT_RE = /[¥￥$]\s?\d|\d+(\.\d+)?\s?元|订单号|订单金额|应付|合计|共\s?\d+\s?件/;
const DANGER_CLASS_RE = /pay|buy|submit|confirm|danger|delete|checkout|order/i;
const SAFE_HINT_RE = /取消|返回|关闭|上一步|cancel|back|close|search|搜索/i;
const SENSITIVE_HOST_RE = /(pay|bank|alipay|tenpay|wallet|checkout|order)/i;

function contextualRisk({ name = "", id = "", className = "", inForm = false, formText = "", host = "", type = "" } = {}) {
  const label = `${name} ${id} ${className}`;
  const reasons = [];
  if (SAFE_HINT_RE.test(String(name || ""))) return null;
  if (HIGH_RISK.test(String(name || ""))) reasons.push("词表:高危");
  if (CONFIRM.test(String(name || ""))) reasons.push("词表:需确认");
  if (DANGER_CLASS_RE.test(label)) reasons.push("类名:危险");
  if (type === "submit") reasons.push("表单提交按钮");
  if (AMOUNT_RE.test(String(formText || ""))) reasons.push("上下文:金额/订单");
  if (SENSITIVE_HOST_RE.test(String(host || "")) && reasons.length) reasons.push("敏感域名");
  if (!reasons.length) return null;
  const isHigh = reasons.some((r) => r === "词表:高危" || r === "上下文:金额/订单" || r === "敏感域名");
  return { level: isHigh ? "high" : "confirm", reasons };
}

test("词表命中高危", () => {
  const r = contextualRisk({ name: "立即付款" });
  assert.equal(r.level, "high");
});

test("只看 class 就能判危险（按钮没文字）", () => {
  const r = contextualRisk({ name: "确定", className: "btn-pay-confirm" });
  assert.equal(r.blocked, undefined);
  assert.ok(r.reasons.some((x) => /类名/.test(x)));
});

test("表单里有金额 → 高危", () => {
  const r = contextualRisk({ name: "确定", formText: "订单金额 ￥199.00 请确认" });
  assert.equal(r.level, "high");
  assert.ok(r.reasons.includes("上下文:金额/订单"));
});

test("type=submit 单独就能判需确认", () => {
  const r = contextualRisk({ name: "好", type: "submit" });
  assert.equal(r.level, "confirm");
  assert.ok(r.reasons.includes("表单提交按钮"));
});

test("取消/关闭这类安全词不拦", () => {
  assert.equal(contextualRisk({ name: "取消付款" }), null);
  assert.equal(contextualRisk({ name: "关闭" }), null);
});

test("普通按钮不判危险", () => {
  assert.equal(contextualRisk({ name: "下一页" }), null);
  assert.equal(contextualRisk({ name: "查看更多", className: "link-btn" }), null);
});

test("敏感域名 + 任一原因 → 升级为高危", () => {
  const r = contextualRisk({ name: "确定", type: "submit", host: "pay.example.com" });
  assert.equal(r.level, "high");
  assert.ok(r.reasons.includes("敏感域名"));
});

test("敏感域名但没有任何危险原因 → 不拦", () => {
  assert.equal(contextualRisk({ name: "下一页", host: "pay.example.com" }), null);
});
