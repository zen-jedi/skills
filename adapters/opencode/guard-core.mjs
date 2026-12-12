// Shared guard core for the OpenCode plugin load paths (1.x `index.mjs` and 2.5.1
// `plugin-251.mjs`). Zero npm dependencies; the only subprocess is
// `python3 <scripts/lcb.py> guard --mode ...` (fail-closed).
import { execFileSync } from "node:child_process";
import { existsSync, lstatSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export const ADAPTER_DIR = dirname(fileURLToPath(import.meta.url));
export const PACKAGE_ROOT = resolve(ADAPTER_DIR, "..", "..");
export const SKILLS_DIR = existsSync(resolve(PACKAGE_ROOT, "skills"))
  ? resolve(PACKAGE_ROOT, "skills")
  : resolve(ADAPTER_DIR, "skills");
export const SCRIPTS_DIR = resolve(PACKAGE_ROOT, "scripts");
export const LCB_CLI_PATH = resolve(PACKAGE_ROOT, "scripts", "lcb.py");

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
export function isGuarded(startDir) {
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

export function runGuard(cliPath, mode, payload, projectRoot) {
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

// `lcbCliPath` is the single option both load paths accept (an absolute path to
// `scripts/lcb.py`, e.g. inside a packed bundle).
export function openCodeGuardCore({ options = {}, projectRoot = null, baseCwd = process.cwd() } = {}) {
  const cliPath =
    typeof options?.lcbCliPath === "string" && options.lcbCliPath.trim()
      ? resolve(options.lcbCliPath)
      : LCB_CLI_PATH;
  return {
    cliPath,
    projectRoot,
    baseCwd,
    isGuarded,
    runGuard: (mode, payload) => runGuard(cliPath, mode, payload, projectRoot),
  };
}
