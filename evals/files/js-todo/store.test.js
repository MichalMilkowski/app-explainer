import { test } from "node:test";
import assert from "node:assert/strict";
import { TodoStore } from "./src/store.js";

test("add and complete", () => {
  const s = new TodoStore();
  s.add("a");
  s.complete(1);
  assert.equal(s.pending().length, 0);
});
