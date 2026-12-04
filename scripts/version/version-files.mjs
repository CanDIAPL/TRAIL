import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";

export const VERSION_FILES = [
  "pyproject.toml",
  "src/trail/__init__.py",
  "package.json",
  "package-lock.json",
];
const VERSION = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/;

export function parseVersion(value) {
  const match = typeof value === "string" && VERSION.exec(value);
  if (!match) throw new Error("Versions must use major.minor.patch");
  const parts = match.slice(1).map(Number);
  if (!parts.every(Number.isSafeInteger)) throw new Error("Version component exceeds the supported range");
  return parts;
}

export function bumpVersion(value, kind) {
  const parts = parseVersion(value);
  const index = ["major", "minor", "patch"].indexOf(kind);
  if (index < 0) throw new Error("Unknown version increment");
  parts[index]++;
  for (let next = index + 1; next < parts.length; next++) parts[next] = 0;
  const version = parts.join(".");
  parseVersion(version);
  return version;
}

function literal(raw, expression, label) {
  const matches = [...raw.matchAll(expression)];
  if (matches.length !== 1) throw new Error(`Expected one version assignment in ${label}`);
  const match = matches[0];
  parseVersion(match[3]);
  return {
    version: match[3],
    replace: version => raw.slice(0, match.index) + match[1] + match[2] + version + match[2] + match[4] + raw.slice(match.index + match[0].length),
  };
}

export function projectVersion(raw) {
  const sections = [...raw.matchAll(/^\[project\][ \t]*\r?$/gm)];
  if (sections.length !== 1) throw new Error("Expected one [project] section in pyproject.toml");
  const start = sections[0].index + sections[0][0].length;
  const tail = raw.slice(start);
  const next = tail.search(/^\[/m);
  const end = next < 0 ? raw.length : start + next;
  const found = literal(raw.slice(start, end), /^([ \t]*version[ \t]*=[ \t]*)(["'])([^"'\r\n]+)\2([ \t]*(?:#[^\r\n]*)?\r?)$/gm, "pyproject.toml [project]");
  return { version: found.version, replace: version => raw.slice(0, start) + found.replace(version) + raw.slice(end) };
}

function jsonFile(raw) {
  return { data: JSON.parse(raw), indent: /\n\t+"/.test(raw) ? "\t" : 2 };
}

export function readVersionFiles(root) {
  const files = Object.fromEntries(VERSION_FILES.map(name => [name, readFileSync(path.join(root, name), "utf8")]));
  const project = projectVersion(files["pyproject.toml"]);
  const runtime = literal(files["src/trail/__init__.py"], /^([ \t]*__version__[ \t]*=[ \t]*)(["'])([^"'\r\n]+)\2([ \t]*(?:#[^\r\n]*)?\r?)$/gm, "trail.__version__");
  const pkg = jsonFile(files["package.json"]);
  const lock = jsonFile(files["package-lock.json"]);
  const versions = [project.version, runtime.version, pkg.data.version, lock.data.version, lock.data.packages?.[""]?.version];
  if (!versions.every(value => value === project.version)) throw new Error("Python, runtime, npm and lockfile versions must match");
  return { version: project.version, project, runtime, pkg, lock };
}

export function writeVersionFiles(root, files, nextVersion) {
  parseVersion(nextVersion);
  files.pkg.data.version = nextVersion;
  files.lock.data.version = nextVersion;
  files.lock.data.packages[""].version = nextVersion;
  const updates = {
    "pyproject.toml": files.project.replace(nextVersion),
    "src/trail/__init__.py": files.runtime.replace(nextVersion),
    "package.json": JSON.stringify(files.pkg.data, null, files.pkg.indent) + "\n",
    "package-lock.json": JSON.stringify(files.lock.data, null, files.lock.indent) + "\n",
  };
  for (const [name, content] of Object.entries(updates)) writeFileSync(path.join(root, name), content, "utf8");
}
