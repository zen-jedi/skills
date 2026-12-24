import { writeSync } from "node:fs";

// Match control messages only at the trusted user-input boundary. Never scan a transcript.
const entryType = "lcb-hold-v1";
const reviewWait = "wait for the author. do not delegate or use tools. reply exactly hold";
const english = /^(?:please,? )?wait(?: for (?:me|the author|my (?:instructions|confirmation|signal)))?$/u;
const noTools = /[,.]? do not (?:delegate or )?use tools(?:\. reply exactly hold)?$/u;
const russian = /^(?:пожалуйста,? )?(?:жди|подожди|погоди|ожидай)(?: (?:меня|автора|моих указаний|моего (?:сигнала|подтверждения)))?(?:[,.]? (?:ничего не делай|не вызывай инструменты|пока я не скажу продолжать))?$/u;

function command(text) {
  return text.trim().toLowerCase().replace(/\s+/gu, " ").replace(/[.!]+$/u, "");
}

export function isHold(text) {
  const value = command(text);
  return value === "hold" || english.test(value.replace(noTools, "")) || russian.test(value)
    || value.endsWith(". " + reviewWait);
}

// Single-request Pi AI callers have no extension events. Put the whole operation
// (including scripted history, streaming and any dispatch) inside the callback.
export async function withHold(userText, run) {
  return isHold(userText) ? "HOLD" : run();
}

function acknowledge(pi, ctx, text) {
  if (ctx.mode === "print" || ctx.mode === "json") {
    // A custom message prevents print mode from repeating a prior assistant
    // answer on resume. Pi forwards extension console logs to stderr.
    pi.sendMessage({ customType: entryType, content: text, display: true }, { triggerTurn: false });
    if (ctx.mode === "print") writeSync(1, text + "\n");
  } else {
    ctx.ui.notify(text, "info");
  }
}

export default function install(pi) {
  let held = true;
  pi.on("session_start", (_event, ctx) => {
    const last = ctx.sessionManager.getEntries().findLast(
      (entry) => entry.type === "custom" && entry.customType === entryType,
    );
    held = last !== undefined && last.data?.held !== false;
  });

  pi.on("input", (event, ctx) => {
    const trusted = event.source === "interactive" || event.source === "rpc";
    if (!held && !(trusted && isHold(event.text))) return;

    // Pi continues to the provider if an input handler throws. Latch before
    // cancelling work, and never release until the journal write succeeds.
    try {
      if (!held) {
        held = true;
        try {
          if (!ctx.isIdle()) ctx.abort();
        } finally {
          pi.appendEntry(entryType, { held: true });
        }
      } else if (trusted && /^(resume|продолжай)$/u.test(command(event.text))) {
        if (ctx.isIdle() && !ctx.hasPendingMessages()) {
          pi.appendEntry(entryType, { held: false });
          held = false;
        } else if (ctx.hasUI) {
          ctx.ui.notify("Still on HOLD. Clear pending messages and resume when idle.", "warning");
        }
      }
      acknowledge(pi, ctx, held ? "HOLD" : "RESUMED");
    } catch {
      console.error("Pi could not save or acknowledge the hold control. Check the session before continuing.");
    }
    return { action: "handled" };
  });

  // Already queued work and custom turns need their own gates. Tool names
  // are deliberately irrelevant, including nested calls and parallel siblings.
  pi.on("before_agent_start", (_event, ctx) => {
    if (held) ctx.abort();
  });
  pi.on("tool_call", () => {
    if (held) return { block: true, terminate: true, reason: "HOLD" };
  });
  pi.on("user_bash", () => {
    if (held) return { result: { output: "HOLD", exitCode: 1, cancelled: true, truncated: false } };
  });
}
