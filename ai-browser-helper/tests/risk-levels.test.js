import { test } from "node:test";
import assert from "node:assert/strict";

// 危险按钮分级规则（与 src/cdp/actions.js 一致）
const HIGH_RISK = /付款|支付|购买|下单|提交订单|确认订单|立即购买|立即下单|转账|充值|提现|删除账号|注销|退订|解绑|pay|purchase|delete account|checkout|place order|buy now/i;
const CONFIRM = /发送|提交|发布|转发|删除|移除|清空|重置|退出|发帖|send|submit|publish|delete|remove|clear|reset|logout/i;
const ACTIONABLE = /^(button|link|menuitem|tab|checkbox|radio|switch|option)$/i;

function classify(node, allowDangerous = false) {
  const label = String(node.name || "");
  if (!ACTIONABLE.test(node.role || "")) return { blocked: false };
  if (!HIGH_RISK.test(label) && !CONFIRM.test(label)) return { blocked: false };
  if (allowDangerous) return { blocked: false, level: HIGH_RISK.test(label) ? "high" : "confirm" };
  return { blocked: true, level: HIGH_RISK.test(label) ? "high" : "confirm" };
}

const btn = (name, role = "button") => ({ name, role });

test("高危词识别为 high 级", () => {
  for (const name of ["立即付款", "确认支付", "提交订单", "删除账号", "Checkout", "Pay now"]) {
    const r = classify(btn(name));
    assert.equal(r.blocked, true, name);
    assert.equal(r.level, "high", name);
  }
});

test("发送/提交类识别为 confirm 级", () => {
  for (const name of ["发送", "提交", "发布", "Delete", "submit"]) {
    const r = classify(btn(name));
    assert.equal(r.blocked, true, name);
    assert.equal(r.level, "confirm", name);
  }
});

test("allowDangerous=true 时放行", () => {
  assert.equal(classify(btn("立即付款"), true).blocked, false);
  assert.equal(classify(btn("发送"), true).blocked, false);
});

test("普通按钮不拦", () => {
  for (const name of ["搜索", "登录", "下一页", "查看更多", "Run ❯"]) {
    assert.equal(classify(btn(name)).blocked, false, name);
  }
});

test("StaticText 里写着「发送」不拦（正文不算按钮）", () => {
  const r = classify({ name: "发送", role: "StaticText" });
  assert.equal(r.blocked, false);
});

test("link 上写「删除」也要确认", () => {
  assert.equal(classify(btn("删除", "link")).blocked, true);
});
