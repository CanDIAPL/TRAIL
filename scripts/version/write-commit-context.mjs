import fs from "node:fs";
import path from "node:path";
import { execSync } from "node:child_process";

function readFlag(v) {
  const s = String(v || "").trim().toLowerCase();
  return s === "1" || s === "true" || s === "yes" || s === "on";
}

function getGitDir() {
  try {
    const out = execSync("git rev-parse --git-dir", { encoding: "utf8" }).trim();
    return out || ".git";
  } catch {
    return ".git";
  }
}

const [, , commitMsgFileArg, sourceArg, shaArg] = process.argv;

// prepare-commit-msg args:
//   $1 commit message file
//   $2 commit source (message|template|merge|squash|commit|...)
//   $3 commit SHA (when source is 'commit' e.g. --amend / -c / -C)
const source = String(sourceArg || "");
const sha = String(shaArg || "");

const isMerge = source === "merge";
const isAmendOrReuse = source === "commit" && Boolean(sha);

const ctx = {
  version: 1,
  commitMsgFile: typeof commitMsgFileArg === "string" ? commitMsgFileArg : "",
  source,
  sha: sha || null,
  isMerge,
  // Skip bumps on --amend. Git reports --amend as source=commit with sha present.
  isAmend: isAmendOrReuse,
  // Optional escape hatch: CC_FORCE_VERSION_BUMP=1 to override skip.
  forceBump: readFlag(process.env.CC_FORCE_VERSION_BUMP),
  wroteAtIso: new Date().toISOString(),
};

const ctxPath = path.join(getGitDir(), "cc_commit_context.json");
try {
  fs.writeFileSync(ctxPath, JSON.stringify(ctx, null, 2) + "\n", "utf8");
} catch {
  // Never block commits if this file can't be written.
}
