import { test } from "node:test";
import assert from "node:assert/strict";
import { originAllowed, expressionAllowed, evaluateConfig } from "../src/cdp/evaluate.js";

// 复刻配置逻辑（扩展里通过 __abhEvalEnv 注入）
const setEnv = (e) => { globalThis.__abhEvalEnv = e; };

test("默认关闭：originAllowed 一律 false", () => {
  setEnv({ enabled: false });
  assert.equal(originAllowed("https://example.com"), false);
  assert.equal(evaluateConfig().enabled, false);
});

test("开启 + 白名单精确匹配", () => {
  setEnv({ enabled: true, allowedOrigins: "example.com, sub.test.org" });
  assert.equal(originAllowed("example.com"), true);
  assert.equal(originAllowed("sub.test.org"), true);
  assert.equal(originAllowed("evil.com"), false);
  assert.equal(originAllowed("notexample.com"), false);
});

test("开启 + 子域名匹配", () => {
  setEnv({ enabled: true, allowedOrigins: "example.com" });
  assert.equal(originAllowed("www.example.com"), true);
  assert.equal(originAllowed("api.example.com"), true);
});

test("通配符 * 允许任意域名", () => {
  setEnv({ enabled: true, allowedOrigins: "*" });
  assert.equal(originAllowed("anything.com"), true);
  assert.equal(evaluateConfig().allowAll, true);
});

test("危险 API 黑名单", () => {
  for (const e of ["fetch('/x')", "new XMLHttpRequest()", "eval('1')",
    "localStorage.getItem('x')", "document.cookie", "import('x')"]) {
    assert.equal(expressionAllowed(e), false, e);
  }
});

test("普通表达式放行", () => {
  for (const e of ["1+1", "document.title", "[...document.querySelectorAll('a')].length", "return 42"]) {
    assert.equal(expressionAllowed(e), true, e);
  }
});
