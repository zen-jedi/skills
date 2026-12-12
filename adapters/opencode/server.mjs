// OpenCode 2.5.1 native plugin (project-bound guard).
//
// ABI verified against the installed `@opencode/cli` 2.5.1 binary (2026-12-12, see
// adapters/opencode/README.md): the loader resolves a plugin *directory* entrypoint via
// package `exports` or `./server.<ext>` and requires `export default { id, setup(input) }`.
// The setup input exposes `tool.hook("execute.before", cb)` (a thrown error from `cb`
// fails the tool call before execution), `permission.hook("evaluate", cb)` (setting
// `effect: "deny"` blocks the action), `event.subscribe({ types })` for `session.idle`,
// and `session.prompt({ sessionID, text })`. There is no `shell.env` hook in 2.5.1.
//
// Guard payload and CLI invocation are shared with the 1.x plugin through
// `adapters/opencode/guard-core.mjs` so both load paths enforce the exact same
// `scripts/lcb.py guard` decisions.
import { openCodeGuardCore } from "./guard-core.mjs";

const GUARDED_TOOLS = new Set([
  "write",
  "edit",
  "apply_patch",
  "applypatch",
  "patch",
  "multiedit",
  "notebook_edit",
  "notebookedit",
  "bash",
  "run_command",
  "shell",
]);

export default {
  id: "lcb",
  async setup(input) {
    const core = openCodeGuardCore({
      options: input?.options,
      // `input.location.project.canonical` is the repository root OpenCode resolved for
      // this session; it is trusted exactly like the 1.x `ctx.worktree` and passed to the
      // guard as `--project-root` so the agent's `cwd` cannot redirect the repository.
      projectRoot:
        typeof input?.location?.project?.canonical === "string" &&
        input.location.project.canonical.trim()
          ? input.location.project.canonical
          : null,
      // `input.location.directory` only resolves relative paths in payloads.
      baseCwd:
        typeof input?.location?.directory === "string" && input.location.directory.trim()
          ? input.location.directory
          : process.cwd(),
    });

    const toolArgs = (call) =>
      call?.input && typeof call.input === "object" && !Array.isArray(call.input)
        ? call.input
        : {};

    // Blocking PreToolUse: a throw from the 2.5.1 `execute.before` callback fails the
    // tool call before execution (host awaits the hook before dispatching the tool).
    input?.tool?.hook?.("execute.before", async (call) => {
      const tool = String(call?.tool || "").trim().toLowerCase();
      if (!GUARDED_TOOLS.has(tool)) {
        return;
      }
      const cwd = core.baseCwd;
      if (!core.isGuarded(cwd)) {
        return;
      }
      const res = await core.runGuard("hook-opencode-pretool", {
        cwd,
        tool,
        args: toolArgs(call),
      });
      if (res.decision !== "allow") {
        throw new Error(
          res.reason ||
            `LCB guard blocked tool '${tool}'. Next: run python3 ${core.cliPath} guard to see the active scope's checks.`,
        );
      }
    });

    // Observation-only extra: `execute.after` records nothing today (no callback body);
    // it is not registered to avoid claiming a post-check that does not exist.

    // Stop hook: on `session.idle`, run the stop guard and, when it blocks, prompt the
    // same session with the reason (continuation-suppressed once per block).
    const stopNotified = new Set();
    // 2.x stop surface: `session.hook("experimental.idle", cb)` fires with
    // `{sessionID, background}` when a session stops. (`session.idle` is a legacy event
    // name that 2.5.1 does not emit; the v2 stream publishes `session.execution.*`.)
    input?.session?.hook?.("experimental.idle", async (info) => {
      const sessionID = info?.sessionID || "default";
      if (!core.isGuarded(core.baseCwd)) {
        return;
      }
      const res = await core.runGuard("hook-opencode-stop", {
        cwd: core.baseCwd,
        continuationActive: stopNotified.has(sessionID),
      });
      if (res.decision !== "allow") {
        stopNotified.add(sessionID);
        if (typeof input?.session?.prompt === "function" && sessionID !== "default") {
          try {
            await input.session.prompt({ sessionID, text: res.reason });
          } catch {
            // prompt rejection must never crash the host hook chain
          }
        }
      } else {
        stopNotified.delete(sessionID);
      }
    });
  },
};
