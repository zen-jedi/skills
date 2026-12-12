// OpenCode 1.19.x plugin load path (`tool.execute.before` / `session.idle` / `config` /
// `shell.env`). OpenCode 2.x does not load this entry: it resolves plugin directories via
// package `exports` or `./server.<ext>` and requires `export default { id, setup(input) }` —
// see `adapters/opencode/plugin-251.mjs`, which `package.json` `exports` points at 2.x hosts.
// Guard logic is shared with the 2.5.1 plugin through `adapters/opencode/guard-core.mjs`.
//
// isGuarded is this plugin's scope/policy probe, re-exported below from the shared
// guard-core so both load paths stay single-source: it walks up from the session
// directory to the nearest repository root and returns true when the repo uses lcb —
// `.lcb/scope.json`, a committed `.lcb-policy.json` (policy-only repos still run the
// guard), or triage's record under `<git-dir>/lcb/` (a missing/replaced scope file at a
// recorded root is a stop the guard must see, not "no scope"). `guard`, not this
// adapter, decides what is a scope.
import {
  LCB_CLI_PATH,
  PACKAGE_ROOT,
  SCRIPTS_DIR,
  SKILLS_DIR,
  isGuarded,
  openCodeGuardCore,
} from "./guard-core.mjs";

// Compatibility re-export: `adapters/opencode/index.mjs:isGuarded` is the documented
// helper for this 1.x entry point; the implementation lives once in guard-core.mjs and
// is the same function both load paths call. The `.lcb-policy.json` marker it honours
// means a policy-only repository still invokes the guard.
export { isGuarded };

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

export default async function lcbOpenCodePlugin(ctx = {}, options = {}) {
  const core = openCodeGuardCore({
    options,
    // The host context names the worktree it started the session in: an absolute root trusted like
    // Claude Code's $CLAUDE_PROJECT_DIR. The guard then judges every tool call against that repository
    // wherever the payload's cwd sits; `ctx.directory` only resolves relative paths.
    projectRoot: typeof ctx?.worktree === "string" && ctx.worktree.trim() ? ctx.worktree : null,
    baseCwd: ctx?.directory || ctx?.worktree || process.cwd(),
  });
  const cliPath = core.cliPath;
  const projectRoot = core.projectRoot;
  const stopNotified = new Set();

  return {
    async config(cfg) {
      cfg.skills ??= {};
      cfg.skills.paths ??= [];
      if (!cfg.skills.paths.includes(SKILLS_DIR)) {
        cfg.skills.paths.push(SKILLS_DIR);
      }

      if (typeof cfg.permission !== "string") {
        cfg.permission ??= {};
        if (typeof cfg.permission.external_directory !== "string") {
          const existing =
            cfg.permission.external_directory &&
            typeof cfg.permission.external_directory === "object"
              ? cfg.permission.external_directory
              : {};
          cfg.permission.external_directory = {
            "*": "ask",
            ...existing,
            [`${SCRIPTS_DIR}/*`]: "allow",
            [`${SCRIPTS_DIR}/**`]: "allow",
            [`${SKILLS_DIR}/*`]: "allow",
            [`${SKILLS_DIR}/**`]: "allow",
          };
        }
      }
    },

    "shell.env": async (_input, output) => {
      output.env ??= {};
      output.env.LCB_ROOT = PACKAGE_ROOT;
      output.env.LCB_BIN = cliPath;
    },

    "tool.execute.before": async (input, output) => {
      const tool = String(input?.tool || "")
        .trim()
        .toLowerCase();
      if (!GUARDED_TOOLS.has(tool)) {
        return;
      }
      const cwd = ctx?.directory || ctx?.worktree || process.cwd();
      if (!isGuarded(cwd)) {
        return;
      }
      const res = core.runGuard("hook-opencode-pretool", {
        cwd,
        tool,
        args:
          output?.args && typeof output.args === "object" && !Array.isArray(output.args)
            ? output.args
            : {},
      });
      if (res.decision !== "allow") {
        throw new Error(
          res.reason ||
            `LCB guard blocked tool '${tool}'. Next: run python3 ${cliPath} guard to see the active scope's checks.`,
        );
      }
    },

    event: async ({ event }) => {
      if (event?.type !== "session.idle") {
        return;
      }
      const cwd = ctx?.directory || ctx?.worktree || core.baseCwd;
      if (!isGuarded(cwd)) {
        return;
      }
      const sessionID = event?.properties?.sessionID || event?.sessionID || "default";
      const res = core.runGuard("hook-opencode-stop", {
        cwd,
        continuationActive: stopNotified.has(sessionID),
      });
      if (res.decision !== "allow") {
        stopNotified.add(sessionID);
        if (typeof ctx?.client?.session?.prompt === "function" && sessionID !== "default") {
          await ctx.client.session
            .prompt({
              path: { id: sessionID },
              body: { parts: [{ type: "text", text: res.reason }] },
            })
            .catch(() => {});
        }
      } else {
        stopNotified.delete(sessionID);
      }
    },
  };
}
