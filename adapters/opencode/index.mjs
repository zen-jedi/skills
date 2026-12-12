import { execFileSync } from "node:child_process";
import { existsSync, lstatSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ADAPTER_DIR = dirname(fileURLToPath(import.meta.url));
const PACKAGE_ROOT = resolve(ADAPTER_DIR, "..", "..");
const SKILLS_DIR = existsSync(resolve(PACKAGE_ROOT, "skills"))
  ? resolve(PACKAGE_ROOT, "skills")
  : resolve(ADAPTER_DIR, "skills");
const SCRIPTS_DIR = resolve(PACKAGE_ROOT, "scripts");
const LCB_CLI_PATH = resolve(PACKAGE_ROOT, "scripts", "lcb.py");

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
]);

function lexists(path) {
  try {
    lstatSync(path);
    return true;
  } catch {
    return false;
  }
}

// `<git-dir>/lcb` of the repository whose top level is `dir` (`.git` is a directory, or a file
// `gitdir: <path>` in a linked worktree); null when it cannot be read.
function scopeRecordDir(dir) {
  const dotGit = join(dir, ".git");
  try {
    const st = lstatSync(dotGit);
    if (st.isDirectory()) {
      return join(dotGit, "lcb");
    }
    const match = /^gitdir:\s*(.+?)\s*$/m.exec(readFileSync(dotGit, "utf8"));
    return match ? join(resolve(dir, match[1]), "lcb") : null;
  } catch {
    return null;
  }
}

// The guard runs when the repository uses lcb: a committed `.lcb-policy.json` at its top (enforced
// without any scope), `.lcb/scope.json`, or triage's record under `<git-dir>/lcb/` (then a missing or
// replaced scope file is a stop the guard must see, not "no scope").
function isGuarded(startDir) {
  if (!startDir || typeof startDir !== "string") {
    return false;
  }
  let cur = resolve(startDir);
  while (true) {
    if (lexists(join(cur, ".lcb", "scope.json"))) {
      return true;
    }
    if (existsSync(join(cur, ".git"))) {
      if (lexists(join(cur, ".lcb-policy.json"))) {
        return true;
      }
      const record = scopeRecordDir(cur);
      return record !== null && lexists(record);
    }
    const parent = dirname(cur);
    if (parent === cur) {
      return false;
    }
    cur = parent;
  }
}

function runGuard(cliPath, mode, payload, projectRoot) {
  const guardArgs = ["guard", "--mode", mode];
  if (projectRoot && typeof projectRoot === "string" && projectRoot.trim()) {
    guardArgs.push("--project-root", projectRoot);
  }
  try {
    const stdout = execFileSync("python3", [cliPath, ...guardArgs], {
      input: JSON.stringify(payload),
      encoding: "utf8",
      timeout: 15000,
      stdio: ["pipe", "pipe", "pipe"],
    });
    const parsed = JSON.parse(stdout);
    if (parsed && typeof parsed === "object" && typeof parsed.decision === "string") {
      return parsed;
    }
    return {
      decision: "deny",
      reason: `LCB guard (${mode}) returned malformed payload. Next: run python3 ${cliPath} guard to check the scope, and fix the lcb install if the guard does not print JSON.`,
    };
  } catch (err) {
    const rawOut = err && typeof err.stdout === "string" ? err.stdout.trim() : "";
    if (rawOut.startsWith("{")) {
      try {
        const parsed = JSON.parse(rawOut);
        if (parsed && typeof parsed === "object" && typeof parsed.decision === "string") {
          return parsed;
        }
      } catch {
        // fall through to fail-closed deny
      }
    }
    const detail = err instanceof Error ? err.message : String(err);
    return {
      decision: "deny",
      reason: `LCB guard (${mode}) execution failed: ${detail}. Next: check that python3 and ${cliPath} run, then retry the tool call.`,
    };
  }
}

export default async function lcbOpenCodePlugin(ctx = {}, options = {}) {
  const cliPath =
    typeof options?.lcbCliPath === "string" && options.lcbCliPath.trim()
      ? resolve(options.lcbCliPath)
      : LCB_CLI_PATH;
  const baseCwd = ctx?.directory || ctx?.worktree || process.cwd();
  // The host context names the worktree it started the session in: an absolute root trusted like
  // Claude Code's $CLAUDE_PROJECT_DIR. The guard then judges every tool call against that repository
  // wherever the payload's cwd sits; `ctx.directory` only resolves relative paths.
  const projectRoot = typeof ctx?.worktree === "string" && ctx.worktree.trim() ? ctx.worktree : null;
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
      const res = runGuard(cliPath, "hook-opencode-pretool", {
        cwd,
        tool,
        args:
          output?.args && typeof output.args === "object" && !Array.isArray(output.args)
            ? output.args
            : {},
      }, projectRoot);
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
      const cwd = ctx?.directory || ctx?.worktree || baseCwd;
      if (!isGuarded(cwd)) {
        return;
      }
      const sessionID = event?.properties?.sessionID || event?.sessionID || "default";
      const res = runGuard(cliPath, "hook-opencode-stop", {
        cwd,
        continuationActive: stopNotified.has(sessionID),
      }, projectRoot);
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
