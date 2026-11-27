import { existsSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const ADAPTER_DIR = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(ADAPTER_DIR, "..", "..");

export const skillsDir = existsSync(resolve(REPO_ROOT, "skills"))
  ? resolve(REPO_ROOT, "skills")
  : resolve(ADAPTER_DIR, "skills");

export const lcbCliPath = resolve(REPO_ROOT, "scripts", "lcb.py");

export async function server() {
  return {
    async config(input) {
      input.skills ??= {};
      input.skills.paths ??= [];
      if (!input.skills.paths.includes(skillsDir)) {
        input.skills.paths.push(skillsDir);
      }
    },
  };
}

export default {
  id: "lcb",
  server,
};
