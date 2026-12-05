import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { spawnSync } from "node:child_process";
import { VERSION_FILES, readVersionFiles, writeVersionFiles } from "../scripts/version/version-files.mjs";

const SOURCE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const HUSKY = path.join(SOURCE, "node_modules/husky/bin.js");
const temporary = [];
const copied = [...VERSION_FILES, ".husky/prepare-commit-msg", ".husky/commit-msg", ".husky/post-commit",
  ...["write-commit-context", "version-files", "bump-post-commit", "check-version"].map(name => `scripts/version/${name}.mjs`)];

afterEach(() => {
  for (const directory of temporary.splice(0)) rmSync(directory, { recursive: true, force: true });
});

function fixture() {
  const directory = mkdtempSync(path.join(tmpdir(), "trail-version-hooks-"));
  temporary.push(directory);
  const root = path.join(directory, "repo");
  mkdirSync(root);
  const env = { ...process.env, GIT_CONFIG_NOSYSTEM: "1", GIT_CONFIG_GLOBAL: path.join(directory, "gitconfig") };
  writeFileSync(env.GIT_CONFIG_GLOBAL, "");
  for (const key of ["HUSKY", "SKIP_VERSION_BUMP", "CC_VERSION_BUMPING", "CC_FORCE_VERSION_BUMP"]) delete env[key];
  function invoke(executable, args, { cwd = root, extraEnv = {}, expected = 0 } = {}) {
    const result = spawnSync(executable, args, { cwd, env: { ...env, ...extraEnv }, encoding: "utf8" });
    assert.equal(result.status, expected, result.stderr || result.error?.message || result.stdout);
    return result;
  }
  const git = (args, options) => invoke("git", args, options);
  git(["init", "--initial-branch=main"]);
  git(["config", "user.name", "TRAIL hook test"]);
  git(["config", "user.email", "trail-hooks@example.invalid"]);
  git(["config", "commit.gpgsign", "false"]);
  git(["config", "core.autocrlf", "false"]);
  for (const name of copied) {
    const destination = path.join(root, name);
    mkdirSync(path.dirname(destination), { recursive: true });
    cpSync(path.join(SOURCE, name), destination);
  }
  // Hook transitions use an explicit fixture baseline, independent of the
  // release version of the repository running this test.
  writeVersionFiles(root, readVersionFiles(root), "0.0.1");
  writeFileSync(path.join(root, "change.txt"), "initial\n");
  invoke(process.execPath, [HUSKY]);
  assert.equal(git(["config", "core.hooksPath"]).stdout.trim(), ".husky/_");
  git(["add", "."]);
  git(["commit", "-m", "chore: initial fixture"]);
  function commit(subject, options = {}) {
    const file = path.join(options.cwd || root, "change.txt");
    writeFileSync(file, readFileSync(file, "utf8") + subject + "\n");
    git(["add", "change.txt"], options);
    return git(["commit", "-m", subject], options);
  }
  return { directory, root, invoke, git, commit };
}

test("patch/minor/major prefixes synchronize all versions in the original commit", () => {
  const f = fixture();
  for (const [subject, version, count] of [["PaTcH(api): fix", "0.0.2", 2], ["MiNoR(science): add", "0.1.0", 3], ["MaJoR(schema): change", "1.0.0", 4]]) {
    f.commit(subject);
    assert.equal(readVersionFiles(f.root).version, version);
    assert.equal(f.git(["rev-list", "--count", "HEAD"]).stdout.trim(), String(count));
    assert.equal(f.git(["log", "-1", "--pretty=%s"]).stdout.trim(), subject);
    assert.equal(f.git(["status", "--porcelain"]).stdout, "");
  }
});

test("ordinary commits, amend and reused messages do not bump twice", () => {
  const f = fixture();
  f.commit("feat: ordinary change");
  assert.equal(readVersionFiles(f.root).version, "0.0.1");
  f.commit("patch: fix");
  f.git(["commit", "--amend", "--no-edit"]);
  assert.equal(readVersionFiles(f.root).version, "0.0.2");
  writeFileSync(path.join(f.root, "change.txt"), "reused message\n");
  f.git(["add", "change.txt"]);
  f.git(["commit", "-C", "HEAD"]);
  assert.equal(readVersionFiles(f.root).version, "0.0.2");
  f.git(["commit", "--amend", "--no-edit"], { extraEnv: { CC_FORCE_VERSION_BUMP: "1" } });
  assert.equal(readVersionFiles(f.root).version, "0.0.3");
});

test("the existing skip and Husky controls preserve explicit release versions", () => {
  const f = fixture();
  f.commit("major: deliberate skip", { extraEnv: { SKIP_VERSION_BUMP: "1" } });
  f.commit("minor: hooks disabled", { extraEnv: { HUSKY: "0" } });
  f.commit("major: recursion guard", { extraEnv: { CC_VERSION_BUMPING: "1" } });
  assert.equal(readVersionFiles(f.root).version, "0.0.1");
  f.commit("patch: enabled again");
  assert.equal(readVersionFiles(f.root).version, "0.0.2");
});

test("a partial commit leaves unrelated staged work out of the automatic amend", () => {
  const f = fixture();
  writeFileSync(path.join(f.root, "unrelated.txt"), "do not include\n");
  f.git(["add", "unrelated.txt"]);
  writeFileSync(path.join(f.root, "change.txt"), "scoped change\n");
  f.git(["commit", "--only", "change.txt", "-m", "patch: scoped fix"]);
  assert.equal(readVersionFiles(f.root).version, "0.0.2");
  assert.equal(f.git(["diff", "--cached", "--name-only"]).stdout.trim(), "unrelated.txt");
  f.git(["cat-file", "-e", "HEAD:unrelated.txt"], { expected: 128 });
});

test("pending version-file edits remain untouched and the skipped bump is reported", () => {
  const f = fixture();
  const filename = path.join(f.root, "package.json");
  const pkg = JSON.parse(readFileSync(filename, "utf8"));
  pkg.description = "uncommitted developer work";
  writeFileSync(filename, JSON.stringify(pkg, null, 2) + "\n");
  const result = f.commit("patch: scoped fix");
  assert.match(result.stderr, /pending version-file edits/);
  assert.equal(readVersionFiles(f.root).version, "0.0.1");
  assert.equal(JSON.parse(readFileSync(filename, "utf8")).description, pkg.description);
});

test("a staged version-file edit is preserved when the working copy matches HEAD", () => {
  const f = fixture();
  const filename = path.join(f.root, "package.json");
  const original = readFileSync(filename, "utf8");
  const pkg = JSON.parse(original);
  pkg.description = "staged developer work";
  const staged = JSON.stringify(pkg, null, 2) + "\n";
  writeFileSync(filename, staged);
  f.git(["add", "package.json"]);
  writeFileSync(filename, original);
  writeFileSync(path.join(f.root, "change.txt"), "partial commit\n");
  const result = f.git(["commit", "--only", "change.txt", "-m", "patch: scoped fix"]);
  assert.match(result.stderr, /pending version-file edits/);
  assert.equal(f.git(["show", ":package.json"]).stdout, staged);
  assert.equal(readFileSync(filename, "utf8"), original);
  assert.equal(readVersionFiles(f.root).version, "0.0.1");
});

test("the CI version check rejects drift between Python and npm", () => {
  const f = fixture();
  const runtime = path.join(f.root, "src/trail/__init__.py");
  writeFileSync(runtime, readFileSync(runtime, "utf8").replace('"0.0.1"', '"0.0.2"'));
  const result = f.invoke(process.execPath, ["scripts/version/check-version.mjs"], { expected: 1 });
  assert.match(result.stderr, /versions must match/);
});

test("linked worktrees keep their own commit context and version files", () => {
  const f = fixture();
  const linked = path.join(f.directory, "linked");
  f.git(["worktree", "add", "--detach", linked]);
  f.invoke(process.execPath, [HUSKY], { cwd: linked });
  f.commit("patch: linked worktree", { cwd: linked });
  assert.equal(readVersionFiles(linked).version, "0.0.2");
  assert.equal(readVersionFiles(f.root).version, "0.0.1");
});
