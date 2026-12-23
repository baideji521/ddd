import { test } from "node:test";
import assert from "node:assert/strict";
import { buildFrameChains } from "../src/cdp/snapshot.js";

test("主 frame 无 chain；同源 iframe 一层 chain 指向主 frame", () => {
  const frames = [
    { id: "main", url: "https://a/", parentId: null },
    { id: "kid", url: "https://a/c.html", parentId: "main" },
  ];
  const sessionOf = new Map([["main", null], ["kid", null]]);
  const c = buildFrameChains(frames, sessionOf);
  assert.deepEqual(c.get("main"), []);
  assert.deepEqual(c.get("kid"), [
    { frameId: "kid", parentFrameId: "main", url: "https://a/c.html", parentSessionId: null },
  ]);
});

test("OOPIF（父会话是主会话）一层 chain 且 parentSessionId=null", () => {
  const frames = [
    { id: "main", url: "https://a/", parentId: null },
    { id: "oopif", url: "https://b/", parentId: "main" },
  ];
  const sessionOf = new Map([["main", null], ["oopif", "S1"]]);
  const c = buildFrameChains(frames, sessionOf);
  assert.deepEqual(c.get("oopif"), [
    { frameId: "oopif", parentFrameId: "main", url: "https://b/", parentSessionId: null },
  ]);
});

test("嵌套 OOPIF：内层 chain 依次带外层 frame 与其父会话", () => {
  const frames = [
    { id: "main", url: "https://a/", parentId: null },
    { id: "b", url: "https://b/", parentId: "main" },
    { id: "c", url: "https://c/", parentId: "b" },
  ];
  const sessionOf = new Map([["main", null], ["b", "S1"], ["c", "S2"]]);
  const c = buildFrameChains(frames, sessionOf);
  assert.deepEqual(c.get("c"), [
    { frameId: "b", parentFrameId: "main", url: "https://b/", parentSessionId: null },
    { frameId: "c", parentFrameId: "b", url: "https://c/", parentSessionId: "S1" },
  ]);
});

test("嵌套同源 iframe（都在主会话）：两层 chain", () => {
  const frames = [
    { id: "main", url: "https://a/", parentId: null },
    { id: "kid", url: "https://a/k", parentId: "main" },
    { id: "grand", url: "https://a/g", parentId: "kid" },
  ];
  const sessionOf = new Map([["main", null], ["kid", null], ["grand", null]]);
  const c = buildFrameChains(frames, sessionOf);
  assert.deepEqual(c.get("grand"), [
    { frameId: "kid", parentFrameId: "main", url: "https://a/k", parentSessionId: null },
    { frameId: "grand", parentFrameId: "kid", url: "https://a/g", parentSessionId: null },
  ]);
});
