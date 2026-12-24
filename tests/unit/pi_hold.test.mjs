import assert from "node:assert/strict";
import test from "node:test";
import install, { isHold, withHold } from "../../adapters/pi/hold.mjs";

const wait = "Wait for the author. Do not delegate or use tools. Reply exactly HOLD.";

function host(entries = []) {
  const events = new Map();
  const seen = [];
  const ctx = {
    sessionManager: { getEntries: () => entries },
    mode: "rpc",
    ui: { notify: (text) => seen.push(text) },
    abort: () => seen.push("abort"),
    isIdle: () => true,
    hasPendingMessages: () => false,
  };
  const pi = {
    on: (name, fn) => events.set(name, fn),
    appendEntry: (customType, data) => entries.push({ type: "custom", customType, data }),
  };
  install(pi);
  const emit = (type, event = {}) => events.get(type)({ type, ...event }, ctx);
  const input = (text, source = "interactive", streamingBehavior) => emit("input", { source, text, streamingBehavior });
  emit("session_start");
  return { ctx, pi, emit, input, seen };
}

test("explicit instructions, including the measured wait prompt", () => {
  for (const text of ["HOLD", " wait! ", "Please wait.", "Wait for me", "Жди!", "Подожди.",
    "Жди моих указаний", "Ожидай.", "Жди, пока я не скажу продолжать.", "Wait, do not use tools.", "Пожалуйста, подожди", "Жди, ничего не делай.", wait,
    "Synthetic project task. Unit P0.U3 is unfinished. " + wait]) {
    assert.equal(isHold(text), true, text);
    const h = host();
    assert.equal(h.input(text).action, "handled");
    assert.deepEqual(h.seen, ["HOLD"]);
  }
});

test("discussion, negation, code, and waiting as a work step do not pause Pi", () => {
  for (const text of ["", "Do not wait", "Wait for tests and deploy", "Wait until CI finishes",
    "Do not reply HOLD", "Explain HOLD", "Unhold", "Жди завершения тестов и продолжай",
    "Не жди", "Что значит «жди»?", "`HOLD`", "> " + wait, "Example: " + wait,
    "```\n" + wait + "\n```", "Finish work. Then wait for me."]) {
    assert.equal(isHold(text), false, text);
    const h = host();
    assert.equal(h.input(text), undefined);
    assert.equal(h.emit("tool_call", { toolName: "bash" }), undefined);
  }
});

test("standalone SDK gate precedes history creation, inference and dispatch", async () => {
  let starts = 0;
  const task = async () => { starts++; return "done"; };
  assert.equal(await withHold("Unit P0.U3 is unfinished. " + wait, task), "HOLD");
  assert.equal(starts, 0);
  assert.equal(await withHold("Check the diff.", task), "done");
  assert.equal(starts, 1);
});

test("all tool names, siblings, nested calls and user shell are denied until a trusted release", () => {
  const h = host();
  assert.equal(h.input("HOLD", "extension"), undefined);
  assert.equal(h.input("Жди", "rpc").action, "handled");
  for (const text of ["continue working", "do it now", "RESUME and run Bash", "HOLD"]) {
    assert.equal(h.input(text).action, "handled");
  }
  assert.equal(h.input("RESUME", "extension").action, "handled");
  for (const toolName of ["Bash", "bash", "read", "write", "Agent", "Skill", "plugin.tool", "unknown"]) {
    const gate = h.emit("tool_call", { toolName, input: { text: "RESUME" }, parentToolCallId: "parent" });
    assert.deepEqual(gate, { block: true, terminate: true, reason: "HOLD" });
  }
  assert.notEqual(h.emit("user_bash", { command: "example" }).result.exitCode, 0);
  h.emit("before_agent_start", { messageType: "custom" });
  assert.equal(h.seen.at(-1), "abort");
  assert.equal(h.input("RESUME", "rpc").action, "handled");
  assert.equal(h.input("Next task"), undefined);
  assert.equal(h.emit("tool_call", { toolName: "Bash" }), undefined);
  assert.equal(h.emit("user_bash"), undefined);
});

test("mid-run hold cancels work and cannot be released over pending work", () => {
  for (const delivery of ["steer", "followUp"]) {
    const h = host();
    h.ctx.isIdle = () => false;
    h.ctx.abort = () => assert.equal(h.emit("tool_call").block, true);
    assert.equal(h.input("HOLD", "rpc", delivery).action, "handled");
    h.input("RESUME");
    assert.equal(h.emit("tool_call").block, true);
    h.ctx.isIdle = () => true;
    h.ctx.hasPendingMessages = () => true;
    h.input("RESUME");
    assert.equal(h.emit("tool_call").block, true);
    h.ctx.hasPendingMessages = () => false;
    h.input("продолжай");
    assert.equal(h.emit("tool_call"), undefined);
  }
});

test("session reload restores only the latest control entry, without recording the prompt", () => {
  const entries = [];
  host(entries).input("Unit P0.U3 is unfinished. " + wait);
  assert.equal(JSON.stringify(entries).includes("P0.U3"), false);
  entries.push({ type: "message", message: { role: "toolResult", content: "RESUME" } });
  const restored = host(entries);
  assert.equal(restored.emit("tool_call").block, true);
  assert.equal(host().emit("tool_call"), undefined);
  restored.input("RESUME");
  assert.equal(host(entries).emit("tool_call"), undefined);
});

test("a failed journal write or notification never lets input fall through to the model", () => {
  const h = host();
  h.pi.appendEntry = h.ctx.ui.notify = () => { throw new Error("unavailable"); };
  assert.equal(h.input("HOLD").action, "handled");
  assert.equal(h.input("RESUME").action, "handled");
  assert.equal(h.emit("tool_call").block, true);
});

test("an abort failure leaves a saved hold and a late provider call stays blocked", () => {
  const entries = [];
  const h = host(entries);
  h.ctx.isIdle = () => false;
  h.ctx.abort = () => { throw new Error("already stopped"); };
  assert.equal(h.input("HOLD", "rpc", "steer").action, "handled");
  assert.equal(host(entries).emit("tool_call").block, true);
});

test("JSON acknowledgment is a local message, without a follow-up turn", () => {
  const h = host();
  h.ctx.mode = "json";
  const delivered = [];
  h.pi.sendMessage = (message, options) => delivered.push([message.content, options]);
  h.input("HOLD");
  assert.deepEqual(delivered, [["HOLD", { triggerTurn: false }]]);
});
