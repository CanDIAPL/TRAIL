// CanDIAPL's SILKEN/MMP commit-prefix workflow, with Python version synchronization.
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { VERSION_FILES, bumpVersion, projectVersion, readVersionFiles, writeVersionFiles } from "./version-files.mjs";

const runGit = (args, opts = {}) => spawnSync("git", args, { encoding: "utf8", ...opts });

function gitOutput(root, args) {
  const result = runGit(args, { cwd: root });
  if (result.status !== 0) throw new Error("Could not read committed version metadata");
  return String(result.stdout || "").trim();
}

function commitContext(root) {
  const directory = gitOutput(root, ["rev-parse", "--git-dir"]);
  const filename = path.join(path.isAbsolute(directory) ? directory : path.join(root, directory), "cc_commit_context.json");
  if (!existsSync(filename)) return null;
  try { return JSON.parse(readFileSync(filename, "utf8")); } catch { return null; }
}

function main() {
  if (process.env.CC_VERSION_BUMPING === "1" || process.env.SKIP_VERSION_BUMP === "1") return;
  const root = gitOutput(process.cwd(), ["rev-parse", "--show-toplevel"]);
  const context = commitContext(root);
  const force = Boolean(context?.forceBump) || process.env.CC_FORCE_VERSION_BUMP === "1";
  if (context?.isAmend && !force) return;
  const subject = gitOutput(root, ["log", "-1", "--pretty=%s"]);
  const kind = /^(patch|minor|major)(\([^)]*\))?:/i.exec(subject)?.[1].toLowerCase();
  if (!kind) return;

  // Do not fold a developer's uncommitted version-file edits into the amend.
  const working = runGit(["diff", "--quiet", "--", ...VERSION_FILES], { cwd: root });
  const staged = runGit(["diff", "--cached", "--quiet", "HEAD", "--", ...VERSION_FILES], { cwd: root });
  if (working.status !== 0 || staged.status !== 0) throw new Error("Commit or restore pending version-file edits before an automatic bump");
  const current = projectVersion(gitOutput(root, ["show", "HEAD:pyproject.toml"])).version;
  const files = readVersionFiles(root);
  if (files.version !== current) throw new Error("Working and committed versions differ");
  const next = bumpVersion(current, kind);
  writeVersionFiles(root, files, next);
  const added = runGit(["add", "--", ...VERSION_FILES], { cwd: root, stdio: "inherit" });
  if (added.status !== 0) throw new Error("Could not stage the synchronized version update");
  // --only preserves unrelated staged paths after a partial/pathspec commit.
  const amended = runGit(["commit", "--amend", "--no-edit", "--no-verify", "--only", "--", ...VERSION_FILES], {
    cwd: root,
    stdio: "inherit",
    env: { ...process.env, CC_VERSION_BUMPING: "1" },
  });
  if (amended.status !== 0) throw new Error("Automatic amend failed; the synchronized version edits remain staged");
}

try { main(); } catch (error) {
  // post-commit cannot undo the original commit; make a skipped bump visible.
  console.error(`[version] ${error.message}`);
  process.exitCode = 1;
}
