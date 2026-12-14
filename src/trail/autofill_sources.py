"""Bounded, immutable GitHub source reads. Repository code is never executed."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .metadata import ValidationError, json_data
from .security import NoRedirect
from .autofill_publication import publication_configuration
from .autofill_fits_profiles import recipe_files, verified_fits_metadata_paths, verified_fits_recipe
from .autofill_identity import identity_document


class AutofillError(Exception):
    def __init__(self, code: str, message: str, status: int = 503):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")
COMMIT = re.compile(r"[0-9a-f]{40}")
SOURCE_SUFFIXES = {".py", ".pyi", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".r", ".jl", ".m", ".pro", ".java", ".kt", ".scala", ".c", ".h", ".cpp", ".hpp", ".cs", ".rb", ".php", ".pl", ".f", ".f90", ".f95", ".f03", ".f08", ".sh", ".bash", ".ps1", ".md", ".rst", ".toml"}
PUBLICATION_NAMES = {"license", "licence", "copying", "authors", "citation.cff", "dockerfile", "setup.cfg", ".readthedocs.yaml", ".readthedocs.yml", "mkdocs.yml", "mkdocs.yaml"}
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


@dataclass(frozen=True)
class GitHubSourceAccess:
    """Short-lived request credential from the authenticated MMP gateway."""

    repository_id: int
    token: str = field(repr=False)


def github_source_access(token: str | None, repository_id: str | None):
    # These headers are parsed only after the normal service/owner authentication.
    # A caller supplies neither for public reads, or both for its GitHub connection.
    if token is None and repository_id is None:
        return None
    if (not isinstance(token, str) or not re.fullmatch(r"[\x21-\x7e]{1,8192}", token)
            or not isinstance(repository_id, str) or not re.fullmatch(r"[1-9][0-9]{0,15}", repository_id)
            or int(repository_id) > 9_007_199_254_740_991):
        raise AutofillError("repository_credentials_invalid", "The gateway must supply valid paired GitHub access headers", 400)
    return GitHubSourceAccess(int(repository_id), token)


@dataclass(frozen=True)
class SourceAuthorization:
    revision: SourceRevision
    repository_id: int
    private: bool
    tree: str
    deadline: float
    reader_identity: object = field(repr=False, compare=False)
    metadata: dict = field(default_factory=dict, repr=False, compare=False)

    def cache_identity(self):
        return {"repositoryId": self.repository_id, "private": self.private}


@contextlib.contextmanager
def source_errors():
    """Upstream errors may contain credentials or private paths; expose fixed text."""
    try:
        yield
    except AutofillError:
        raise
    except urllib.error.HTTPError as exc:
        headers = exc.headers or {}
        retry_after = headers.get("Retry-After", "")
        if exc.code == 429 or (exc.code == 403 and (
            headers.get("X-RateLimit-Remaining") == "0"
            or re.fullmatch(r"[0-9]{1,8}", retry_after)
        )):
            raise AutofillError("source_rate_limited", "GitHub is limiting repository reads; try Auto-fill again later", 429) from None
        if exc.code in {401, 403, 404}:
            raise AutofillError("repository_not_authorized", "The connected GitHub account cannot read this repository revision", 403) from None
        raise AutofillError("source_upstream_error", "Repository source is temporarily unavailable", 503) from None
    except ValidationError:
        raise AutofillError("source_redirect", "Repository source redirects are not allowed", 502) from None
    except (OSError, ValueError, TypeError, KeyError):
        raise AutofillError("source_read_failed", "Repository source could not be read safely", 502) from None


def source_revision(value, bound_repository: str | None) -> SourceRevision:
    json_data(value, max_bytes=32768)
    if not isinstance(value, dict) or value.get("schemaVersion") != 1 or set(value) - {"schemaVersion", "repository", "commit", "subdirectory", "mode", "catalogue"}:
        raise ValidationError("Autofill requires schemaVersion, repository, and an immutable commit")
    publication_configuration(value)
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

    def __init__(self, *, access: GitHubSourceAccess | None = None, fetch=None):
        self._access = access
        self._identity = object()
        self._fetch_override = fetch

    def for_access(self, access: GitHubSourceAccess | None):
        # A new reader owns each request's credential. Never mutate a global reader
        # while other users, cache hits or in-flight analyses are using it.
        return GitHubSourceReader(access=access, fetch=self._fetch_override)

    def authorize(self, revision: SourceRevision) -> SourceAuthorization:
        deadline = time.monotonic() + self.deadline_seconds
        base = "/repos/" + revision.repository
        token = self._access.token if self._access else ""
        with source_errors():
            repository = self._json(base, token, deadline)
            if not isinstance(repository, dict):
                raise AutofillError("source_invalid", "GitHub returned invalid repository metadata", 502)
            repository_id = repository.get("id")
            if (type(repository_id) is not int or not 0 < repository_id <= 9_007_199_254_740_991
                    or not isinstance(repository.get("full_name"), str)
                    or repository["full_name"].lower() != revision.repository
                    or type(repository.get("private")) is not bool):
                raise AutofillError("repository_identity_mismatch", "GitHub did not return the bound repository identity", 403)
            if self._access and repository_id != self._access.repository_id:
                raise AutofillError("repository_identity_mismatch", "GitHub did not return the bound repository identity", 403)
            if repository["private"] and not self._access:
                raise AutofillError("repository_not_authorized", "Connect GitHub to read this private repository", 403)
            # Metadata permission alone is insufficient: the current token must
            # also be able to read the requested immutable commit's contents.
            commit = self._json(base + "/git/commits/" + revision.commit, token, deadline)
            if (not isinstance(commit, dict) or commit.get("sha") != revision.commit
                    or not isinstance(commit.get("tree"), dict)
                    or not COMMIT.fullmatch(str(commit["tree"].get("sha", "")))):
                raise AutofillError("revision_mismatch", "Repository did not return the requested immutable revision", 422)
            metadata = {key: repository[key] for key in ("name", "full_name", "description", "homepage", "language", "default_branch")
                        if isinstance(repository.get(key), str) and len(repository[key]) <= 2048}
            metadata.update(private=repository["private"], archived=repository.get("archived") is True)
            if isinstance(repository.get("topics"), list):
                metadata["topics"] = [item for item in repository["topics"][:32] if isinstance(item, str) and len(item) <= 80]
            if isinstance(repository.get("license"), dict):
                metadata["license"] = {key: repository["license"][key] for key in ("spdx_id", "name", "url")
                                       if isinstance(repository["license"].get(key), str) and len(repository["license"][key]) <= 256}
            return SourceAuthorization(revision, repository_id, repository["private"], commit["tree"]["sha"], deadline, self._identity, metadata)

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
    def _eligible(path: str, prefix: str, publication: bool = False) -> bool:
        parts = PurePosixPath(path).parts
        if not parts or path.startswith("/") or "\\" in path or any(part in {".", ".."} or part.lower() in EXCLUDED_PARTS or SECRET_NAME.search(part) for part in parts):
            return False
        if publication and any(part.lower() in {"third_party", "third-party", "thirdparty", "external", "deps"} for part in parts[:-1]):
            return False
        if prefix and not path.startswith(prefix + "/"):
            return False
        name = parts[-1].lower()
        if name.endswith((".pem", ".key", ".p12", ".pfx", ".lock")):
            return False
        return name in MANIFEST_NAMES or PurePosixPath(name).suffix in SOURCE_SUFFIXES or publication and name in PUBLICATION_NAMES

    @staticmethod
    def _priority(item, *, publication: bool = False):
        name = PurePosixPath(item["path"]).name.lower()
        priority = 0 if name in MANIFEST_NAMES or name.startswith("readme") else 1 if any(part in name for part in ("cli", "main", "command", "argument", "input", "output")) else 2
        if publication:
            if name in PUBLICATION_NAMES:
                priority = -1
            elif identity_document(item["path"]):
                priority = 0
            elif priority == 2 and any(part in name for part in ("entrypoint", "fits", "cube", "wcs", "spectrum", "spectral")):
                priority = 1
        return priority, item["path"].count("/"), item["path"]

    def read(self, revision: SourceRevision, authorization: SourceAuthorization | None = None, *, publication: bool = False) -> dict:
        authorization = authorization or self.authorize(revision)
        if authorization.reader_identity is not self._identity or authorization.revision != revision:
            raise AutofillError("repository_not_authorized", "Repository authorization does not match this request", 403)
        deadline = authorization.deadline
        base = "/repos/" + revision.repository
        token = self._access.token if self._access else ""
        max_files = 40 if publication else self.max_files
        max_file_bytes = 65536 if publication else self.max_file_bytes
        max_total_bytes = 327680 if publication else self.max_total_bytes
        with source_errors():
            tree = self._json(base + "/git/trees/" + authorization.tree + "?recursive=1", token, deadline)
            if not isinstance(tree, dict):
                raise AutofillError("source_invalid", "Repository returned invalid source metadata", 502)
            entries = tree.get("tree")
            if tree.get("sha") != authorization.tree or not isinstance(entries, list):
                raise AutofillError("source_invalid", "Repository returned invalid source metadata", 502)
            supported = [item for item in entries if isinstance(item, dict) and item.get("type") == "blob" and item.get("mode") in {"100644", "100755"} and isinstance(item.get("path"), str) and self._eligible(item["path"], revision.subdirectory, publication) and type(item.get("size")) is int and item["size"] >= 0 and COMMIT.fullmatch(str(item.get("sha", "")))]
            eligible = [item for item in supported if item["size"] <= max_file_bytes]
            audited = set(recipe_files(revision)) if publication else set()
            audited_metadata = set(verified_fits_metadata_paths(revision)) if publication else set()
            # A pinned source-audit contract already covers the model's
            # scientific interface. Preserve every required code and doc blob,
            # then limit extra context only for that exact complete recipe.
            required = audited | audited_metadata
            required_sizes = [item["size"] for item in eligible if item["path"] in required]
            complete_audit = (
                bool(audited) and 0 < len(required) <= 18 and not tree.get("truncated")
                and len(required_sizes) == len(required)
                and {item["path"] for item in eligible if item["path"] in required} == required
                and sum(required_sizes) <= max_total_bytes
            )
            if complete_audit:
                max_files = 18
            eligible.sort(key=lambda item: (item["path"] not in audited, item["path"] not in audited_metadata,
                                             self._priority(item, publication=publication)))
            narrowed = None
            if complete_audit and not authorization.private:
                relevant = [index for index, item in enumerate(eligible)
                            if item["path"] in required
                            or item["size"] <= 10000 and identity_document(item["path"])]
                last = relevant[-1]
                # Guarantee that the old selection could read every required
                # file and every small identity document in this exact prefix.
                # Keep full reads for changed revisions, truncated trees,
                # private sources, or ambiguous byte/file-budget boundaries.
                if (len(relevant) < min(max_files, len(eligible)) and last < max_files
                        and sum(item["size"] for item in eligible[:last + 1]) <= max_total_bytes):
                    narrowed = [eligible[index] for index in relevant]

            texts = {} if narrowed is not None else None

            def read_text(item):
                key = (item["sha"], item["size"])
                if texts is not None and key in texts:
                    return texts[key]
                blob = self._json(base + "/git/blobs/" + item["sha"], token, deadline)
                if not isinstance(blob, dict) or blob.get("sha") != item["sha"] or blob.get("encoding") != "base64" or not isinstance(blob.get("content"), str):
                    raise AutofillError("source_invalid", "Repository returned invalid source data", 502)
                raw = base64.b64decode("".join(blob["content"].split()), validate=True)
                if len(raw) != item["size"] or len(raw) > max_file_bytes or hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest() != item["sha"]:
                    raise AutofillError("source_integrity", "Repository source failed its immutable content check", 502)
                try:
                    text = raw.decode("utf-8")
                except UnicodeDecodeError:
                    text = None
                if text is not None and "\0" in text:
                    text = None
                if texts is not None:
                    texts[key] = text
                return text

            def collect(items):
                files, total, omitted = [], 0, len(supported) - len(items)
                for item in items:
                    if len(files) >= max_files or total + item["size"] > max_total_bytes:
                        omitted += 1
                        continue
                    text = read_text(item)
                    if text is None:
                        omitted += 1
                        continue
                    files.append({"path": item["path"], "gitBlob": item["sha"], "content": text})
                    total += item["size"]
                return files, total, omitted

            if narrowed is not None:
                files, total, omitted = collect(narrowed)
                # If any selected input was not text, or the exact audited
                # recipe did not validate, keep the previous bounded policy.
                # Reuse only blobs already validated in this authorized read.
                if len(files) != len(narrowed) or verified_fits_recipe({"files": files}, revision) is None:
                    files, total, omitted = collect(eligible)
            else:
                files, total, omitted = collect(eligible)
            if not files:
                raise AutofillError("source_empty", "No supported bounded source files were found in this revision", 422)
            result = {**revision.public(), **authorization.cache_identity(), "files": files, "filesRead": len(files), "bytesRead": total, "truncated": bool(tree.get("truncated")) or omitted > 0, "coverage": "bounded static source selection", "eligibleFiles": len(supported), "omittedFiles": omitted}
            if publication:
                metadata_path = ".candiapl-repository-metadata.json"
                if any(item["path"] == metadata_path for item in files):
                    raise AutofillError("source_invalid", "A generated context path conflicts with repository source", 422)
                metadata = json.dumps(authorization.metadata, indent=2, sort_keys=True)
                files.append({"path": metadata_path, "content": metadata, "sourceKind": "repository-metadata",
                              "sourceUrl": "https://github.com/" + revision.repository,
                              "sha256": hashlib.sha256(metadata.encode()).hexdigest()})
                result["filesRead"] = len(files)
                result["bytesRead"] += len(metadata.encode())
                from .autofill_documents import BADGE_WORD, IMAGE_SUFFIXES, LOGO_WORD, MAX_LOGO_BYTES
                images = []
                for item in entries:
                    if (not isinstance(item, dict) or item.get("type") != "blob" or item.get("mode") not in {"100644", "100755"}
                            or not isinstance(item.get("path"), str) or type(item.get("size")) is not int
                            or not 0 < item["size"] <= MAX_LOGO_BYTES or not COMMIT.fullmatch(str(item.get("sha", "")))):
                        continue
                    path = item["path"]
                    parts = PurePosixPath(path).parts
                    if (not parts or len(path) > 1024 or path.startswith("/") or "\\" in path or any(ord(c) < 32 for c in path)
                            or any(part in {".", ".."} or part.lower() in EXCLUDED_PARTS or SECRET_NAME.search(part) for part in parts)
                            or revision.subdirectory and not path.startswith(revision.subdirectory + "/")
                            or PurePosixPath(path).suffix.lower() not in IMAGE_SUFFIXES or not LOGO_WORD.search(path)
                            or BADGE_WORD.search(path)):
                        continue
                    encoded = urllib.parse.quote(path, safe="/")
                    images.append({"kind": "repository", "repository": revision.repository, "commit": revision.commit,
                                   "gitBlob": item["sha"], "bytes": item["size"], "sourcePath": path,
                                   "sourceUrl": "https://github.com/" + revision.repository + "/blob/" + revision.commit + "/" + encoded,
                                   "rawUrl": "https://raw.githubusercontent.com/" + revision.repository + "/" + revision.commit + "/" + encoded,
                                   "description": "Repository branding asset: " + path})
                result["_brandingCandidates"] = sorted(images, key=lambda item: (item["sourcePath"].count("/"), item["sourcePath"]))[:12]
            return result

    def read_logo(self, candidate: dict, revision: SourceRevision, authorization: SourceAuthorization):
        from .autofill_documents import logo_asset, public_logo_asset, MAX_LOGO_BYTES
        if candidate.get("kind") != "repository":
            return public_logo_asset(candidate)
        if (authorization.reader_identity is not self._identity or authorization.revision != revision
                or candidate.get("repository") != revision.repository or candidate.get("commit") != revision.commit
                or not COMMIT.fullmatch(str(candidate.get("gitBlob", ""))) or type(candidate.get("bytes")) is not int
                or not 0 < candidate["bytes"] <= MAX_LOGO_BYTES):
            raise AutofillError("repository_not_authorized", "Logo source does not match the authorized repository", 403)
        token = self._access.token if self._access else ""
        with source_errors():
            blob = self._json("/repos/" + revision.repository + "/git/blobs/" + candidate["gitBlob"], token, authorization.deadline)
            if not isinstance(blob, dict) or blob.get("sha") != candidate["gitBlob"] or blob.get("encoding") != "base64" or not isinstance(blob.get("content"), str):
                raise AutofillError("source_invalid", "Repository returned invalid logo data", 502)
            raw = base64.b64decode("".join(blob["content"].split()), validate=True)
            if len(raw) != candidate["bytes"] or hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest() != candidate["gitBlob"]:
                raise AutofillError("source_integrity", "Repository logo failed its immutable content check", 502)
            return logo_asset(raw, candidate)
