"""Bounded, immutable GitHub source reads. Repository code is never executed."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .metadata import ValidationError, json_data
from .security import NoRedirect


class AutofillError(Exception):
    def __init__(self, code: str, message: str, status: int = 503):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")
COMMIT = re.compile(r"[0-9a-f]{40}")
SOURCE_SUFFIXES = {".py", ".pyi", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".r", ".jl", ".m", ".pro", ".java", ".kt", ".scala", ".c", ".h", ".cpp", ".hpp", ".cs", ".rb", ".php", ".pl", ".f", ".f90", ".f95", ".f03", ".f08", ".sh", ".bash", ".ps1", ".md", ".rst", ".toml"}
MANIFEST_NAMES = {"package.json", "pyproject.toml", "cargo.toml", "go.mod", "composer.json", "cmakelists.txt", "makefile", "trail-tool.json"}
EXCLUDED_PARTS = {".git", ".svn", ".hg", ".ssh", ".aws", ".azure", ".config", "node_modules", "vendor", "venv", ".venv", "__pycache__", "dist", "build", "data", "datasets", "fixtures"}
SECRET_NAME = re.compile(r"(^\.env($|[.\-_]))|(^|[._-])(secret|secrets|credential|credentials|token|tokens|password|passwords)([._-]|$)", re.I)


@dataclass(frozen=True)
class SourceRevision:
    repository: str
    commit: str
    subdirectory: str = ""

    def public(self):
        return {"repository": self.repository, "commit": self.commit, "subdirectory": self.subdirectory}


def source_revision(value, bound_repository: str | None) -> SourceRevision:
    json_data(value, max_bytes=4096)
    if not isinstance(value, dict) or value.get("schemaVersion") != 1 or set(value) - {"schemaVersion", "repository", "commit", "subdirectory"}:
        raise ValidationError("Autofill requires schemaVersion, repository and an immutable commit")
    repository, commit, directory = value.get("repository"), value.get("commit"), value.get("subdirectory", "")
    if not isinstance(repository, str) or not REPOSITORY.fullmatch(repository) or repository.split("/")[1] in {".", ".."}:
        raise ValidationError("repository must be a GitHub owner/repository name")
    repository = repository.lower()
    if not isinstance(bound_repository, str) or bound_repository.lower() != repository:
        raise AutofillError("repository_not_authorized", "The gateway must authorize this registered repository", 403)
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        raise ValidationError("commit must be a complete lowercase immutable Git SHA")
    if not isinstance(directory, str) or len(directory) > 256 or "\\" in directory or directory.startswith("/") or any(ord(c) < 32 for c in directory) or (directory and any(part in {"", ".", ".."} for part in directory.split("/"))):
        raise ValidationError("subdirectory must be a bounded relative repository directory")
    return SourceRevision(repository, commit, directory)


def configured_secret(name: str) -> str:
    """Only deployment configuration selects a credential file; never requests."""
    path = os.environ.get(name + "_FILE", "")
    if path:
        with Path(path).open("rb") as stream:
            raw = stream.read(8193)
        if len(raw) > 8192:
            raise AutofillError("credential_configuration", "The configured credential is invalid")
        value = raw.decode("utf-8").strip()
    else:
        value = os.environ.get(name, "").strip()
    if any(ord(char) < 33 for char in value) or len(value) > 8192:
        raise AutofillError("credential_configuration", "The configured credential is invalid")
    return value


class GitHubSourceReader:
    max_files = 24
    max_file_bytes = 32768
    max_total_bytes = 262144
    deadline_seconds = 45

    def __init__(self, *, private_repositories=(), repository_token="", fetch=None):
        self.private_repositories = {name.lower() for name in private_repositories}
        if any(not REPOSITORY.fullmatch(name) for name in self.private_repositories):
            raise AutofillError("repository_configuration", "Private repository configuration is invalid")
        self._repository_token = repository_token
        self._fetch_override = fetch

    @classmethod
    def from_environment(cls):
        names = [name.strip() for name in os.environ.get("TRAIL_AUTOFILL_PRIVATE_REPOSITORIES", "").split(",") if name.strip()]
        return cls(private_repositories=names, repository_token=configured_secret("TRAIL_AUTOFILL_REPOSITORY_TOKEN"))

    def authorize_cached(self, revision: SourceRevision, source: dict):
        if source.get("private") and (revision.repository not in self.private_repositories or not self._repository_token):
            raise AutofillError("repository_not_authorized", "Private repository analysis is not authorized", 403)

    def _json(self, path: str, token: str, deadline: float):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AutofillError("source_timeout", "Repository source read exceeded its time budget", 504)
        if self._fetch_override:
            return self._fetch_override(path, token)
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "CanDIAPL-TRAIL-autofill/0.0.1"}
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request("https://api.github.com" + path, headers=headers)
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=min(10, remaining)) as response:
            # read1 performs at most one underlying buffered read. Recheck the
            # cumulative budget between chunks; a slowly streaming response must
            # not keep resetting a socket timeout for the whole metadata body.
            payload = bytearray()
            while len(payload) <= 4_194_304:
                if time.monotonic() >= deadline:
                    raise AutofillError("source_timeout", "Repository source read exceeded its time budget", 504)
                chunk = response.read1(min(65536, 4_194_305 - len(payload)))
                if not chunk:
                    break
                payload.extend(chunk)
        if len(payload) > 4_194_304:
            raise AutofillError("source_too_large", "Repository metadata exceeded the bounded analysis limit", 422)
        return json.loads(payload)

    @staticmethod
    def _eligible(path: str, prefix: str) -> bool:
        parts = PurePosixPath(path).parts
        if not parts or path.startswith("/") or "\\" in path or any(part in {".", ".."} or part.lower() in EXCLUDED_PARTS or SECRET_NAME.search(part) for part in parts):
            return False
        if prefix and not path.startswith(prefix + "/"):
            return False
        name = parts[-1].lower()
        if name.endswith((".pem", ".key", ".p12", ".pfx", ".lock")):
            return False
        return name in MANIFEST_NAMES or PurePosixPath(name).suffix in SOURCE_SUFFIXES

    @staticmethod
    def _priority(item):
        name = PurePosixPath(item["path"]).name.lower()
        priority = 0 if name in MANIFEST_NAMES or name.startswith("readme") else 1 if any(part in name for part in ("cli", "main", "command", "argument", "input", "output")) else 2
        return priority, item["path"].count("/"), item["path"]

    def read(self, revision: SourceRevision) -> dict:
        deadline = time.monotonic() + self.deadline_seconds
        base = "/repos/" + revision.repository
        token, private = "", False
        try:
            try:
                repository = self._json(base, "", deadline)
            except urllib.error.HTTPError as exc:
                if exc.code != 404 or revision.repository not in self.private_repositories or not self._repository_token:
                    raise
                token = self._repository_token
                repository = self._json(base, token, deadline)
            private = bool(repository.get("private"))
            self.authorize_cached(revision, {"private": private})
            if private:
                token = self._repository_token
            commit = self._json(base + "/git/commits/" + revision.commit, token, deadline)
            if commit.get("sha") != revision.commit or not COMMIT.fullmatch(str(commit.get("tree", {}).get("sha", ""))):
                raise AutofillError("revision_mismatch", "Repository did not return the requested immutable revision", 422)
            tree = self._json(base + "/git/trees/" + commit["tree"]["sha"] + "?recursive=1", token, deadline)
            entries = tree.get("tree")
            if tree.get("sha") != commit["tree"]["sha"] or not isinstance(entries, list):
                raise AutofillError("source_invalid", "Repository returned invalid source metadata", 502)
            supported = [item for item in entries if isinstance(item, dict) and item.get("type") == "blob" and item.get("mode") in {"100644", "100755"} and isinstance(item.get("path"), str) and self._eligible(item["path"], revision.subdirectory) and type(item.get("size")) is int and item["size"] >= 0 and COMMIT.fullmatch(str(item.get("sha", "")))]
            eligible = [item for item in supported if item["size"] <= self.max_file_bytes]
            eligible.sort(key=self._priority)
            files, total, omitted = [], 0, len(supported) - len(eligible)
            for item in eligible:
                if len(files) >= self.max_files or total + item["size"] > self.max_total_bytes:
                    omitted += 1
                    continue
                blob = self._json(base + "/git/blobs/" + item["sha"], token, deadline)
                if blob.get("sha") != item["sha"] or blob.get("encoding") != "base64" or not isinstance(blob.get("content"), str):
                    raise AutofillError("source_invalid", "Repository returned invalid source data", 502)
                raw = base64.b64decode("".join(blob["content"].split()), validate=True)
                if len(raw) != item["size"] or len(raw) > self.max_file_bytes or hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest() != item["sha"]:
                    raise AutofillError("source_integrity", "Repository source failed its immutable content check", 502)
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    omitted += 1
                    continue
                if "\0" in text:
                    omitted += 1
                    continue
                files.append({"path": item["path"], "gitBlob": item["sha"], "content": text})
                total += len(raw)
            if not files:
                raise AutofillError("source_empty", "No supported bounded source files were found in this revision", 422)
            return {**revision.public(), "private": private, "files": files, "filesRead": len(files), "bytesRead": total, "truncated": bool(tree.get("truncated")) or omitted > 0, "coverage": "bounded static source selection", "eligibleFiles": len(supported), "omittedFiles": omitted}
        except AutofillError:
            raise
        except urllib.error.HTTPError as exc:
            code = "repository_unavailable" if exc.code in {401, 403, 404} else "source_upstream_error"
            raise AutofillError(code, "Repository revision is unavailable to the configured source reader", 422 if exc.code == 404 else 503) from None
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise AutofillError("source_read_failed", "Repository source could not be read safely", 502) from None
