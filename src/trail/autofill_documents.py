"""Bounded public linked documentation and verified logo reads for publication drafts.

Every external connection is anonymous HTTPS to a DNS-checked public address,
pinned for the TLS connection. Redirects are revalidated. Repository credentials
are never passed to this reader. No source text is executed.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
import urllib.parse
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import PurePosixPath

from .autofill_publication import public_url
from .metadata import ValidationError

MAX_DOCUMENTS = 5
MAX_DOCUMENT_BYTES = 196608
MAX_DOCUMENT_TEXT = 32768
MAX_TOTAL_TEXT = 131072
MAX_LOGO_BYTES = 2 * 1024 * 1024
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}
LOGO_WORD = re.compile(r"logo|wordmark|brand.?mark|site.?brand", re.I)
BADGE_WORD = re.compile(r"badge|shields\.io|travis|codecov|coveralls|actions/workflows|build.?status|donate|sponsor", re.I)
URL_PATTERN = re.compile(r"https://[^\s<>\"'\]\[()]+")
MARKDOWN_LINK = re.compile(r"(!?)\[([^\]\n]*)\]\(\s*<?([^\s)>]+)>?(?:\s+[\"'][^\"']*[\"'])?\s*\)")
SECRET_PATH = re.compile(r"(^|[./_-])(secret|credential|token|password|oauth|login|logout|authorize)([./_-]|$)", re.I)


class DocumentError(Exception):
    pass


def safe_document_url(value):
    try:
        value = public_url(value)
        parsed = urllib.parse.urlsplit(value)
    except (ValidationError, ValueError, TypeError):
        raise DocumentError("unsupported_public_document_url") from None
    if parsed.query or SECRET_PATH.search(urllib.parse.unquote(parsed.path)) or len(parsed.path) > 1600:
        raise DocumentError("unsupported_public_document_url")
    return urllib.parse.urlunsplit(("https", parsed.netloc.lower(), parsed.path or "/", "", ""))


def _public_addresses(host):
    try:
        rows = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError:
        raise DocumentError("document_dns_unavailable") from None
    addresses = list(dict.fromkeys(row[4][0] for row in rows))
    if not addresses:
        raise DocumentError("document_dns_unavailable")
    for address in addresses:
        try:
            value = ipaddress.ip_address(address)
        except ValueError:
            raise DocumentError("document_address_not_public") from None
        if not value.is_global or value.is_multicast or value.is_unspecified or value.is_reserved:
            raise DocumentError("document_address_not_public")
    return addresses


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, address, timeout):
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self._address = address

    def connect(self):
        # No second DNS lookup and no environment proxy/netrc/cookie behavior.
        sock = socket.create_connection((self._address, 443), self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


class PublicDocumentReader:
    def __init__(self, *, fetch=None, deadline_seconds=25):
        self._fetch = fetch
        self.deadline_seconds = deadline_seconds

    def get(self, url, maximum, deadline):
        url = safe_document_url(url)
        if time.monotonic() >= deadline:
            raise DocumentError("document_time_limit")
        if self._fetch:
            raw = self._fetch(url, maximum, deadline)
            if not isinstance(raw, dict) or not isinstance(raw.get("body"), bytes) or len(raw["body"]) > maximum:
                raise DocumentError("document_size_limit")
            return {**raw, "url": url}
        for redirect in range(3):
            parsed = urllib.parse.urlsplit(url)
            address = _public_addresses(parsed.hostname)[0]
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DocumentError("document_time_limit")
            connection = _PinnedHTTPSConnection(parsed.hostname, address, min(8, remaining))
            try:
                connection.request("GET", parsed.path or "/", headers={
                    "Host": parsed.hostname, "User-Agent": "CanDIAPL-publication-source-reader/1",
                    "Accept": "text/html,text/plain,text/markdown,application/json,image/png,image/jpeg,image/webp;q=0.8",
                    "Accept-Encoding": "identity",
                })
                response = connection.getresponse()
                if response.status in {301, 302, 303, 307, 308}:
                    destination = response.getheader("Location", "")
                    if redirect == 2 or not destination:
                        raise DocumentError("document_redirect_limit")
                    url = safe_document_url(urllib.parse.urljoin(url, destination))
                    continue
                if response.status != 200:
                    raise DocumentError("document_unavailable")
                if response.getheader("Content-Encoding", "identity").strip().lower() not in {"", "identity"}:
                    raise DocumentError("document_encoding_not_supported")
                length = response.getheader("Content-Length")
                if length is not None and (not re.fullmatch(r"[0-9]+", length) or int(length) > maximum):
                    raise DocumentError("document_size_limit")
                raw = bytearray()
                while len(raw) <= maximum:
                    if time.monotonic() >= deadline:
                        raise DocumentError("document_time_limit")
                    block = response.read1(min(16384, maximum + 1 - len(raw)))
                    if not block:
                        break
                    raw.extend(block)
                if len(raw) > maximum or length is not None and len(raw) != int(length):
                    raise DocumentError("document_size_limit")
                return {"url": url, "mediaType": response.getheader("Content-Type", "").split(";", 1)[0].lower(),
                        "body": bytes(raw)}
            except (OSError, http.client.HTTPException, ssl.SSLError):
                raise DocumentError("document_unavailable") from None
            finally:
                connection.close()
        raise DocumentError("document_redirect_limit")


class _DocumentHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.links, self.images, self.stack = [], [], [], []
        self.size = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        excluded = tag in {"script", "style", "noscript", "iframe", "svg", "form", "nav", "footer"}
        excluded = excluded or bool(re.search(r"(?:^|\s)(?:sidebar|bd-sidebar|sphinxsidebar|toc|navigation)(?:\s|$)", attrs.get("class", "")))
        parent_skip = bool(self.stack and self.stack[-1][1])
        skip = excluded or parent_skip
        if tag not in {"meta", "link", "img", "br", "hr", "input", "source", "wbr", "area", "base", "embed", "param"}:
            self.stack.append((tag, skip))
        if tag == "a" and attrs.get("href") and not any(parent in {"script", "style", "noscript", "iframe", "svg", "form"} for parent, _ in self.stack):
            self.links.append((attrs["href"], attrs.get("title", "")))
        # A site header often carries the real logo even when navigation is skipped.
        if tag == "img" and attrs.get("src"):
            hint = " ".join(attrs.get(key, "") for key in ("alt", "class", "id", "title"))
            self.images.append((attrs["src"], hint))
        if tag in {"p", "div", "section", "h1", "h2", "h3", "h4", "li", "pre", "br", "table", "tr"} and not skip:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break
        if tag in {"p", "div", "section", "h1", "h2", "h3", "h4", "li", "pre", "tr"}:
            self.parts.append("\n")

    def handle_data(self, text):
        if self.stack and self.stack[-1][1] or self.size >= MAX_DOCUMENT_TEXT * 2:
            return
        self.parts.append(text)
        self.size += len(text)

    def text(self):
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in "".join(self.parts).splitlines()]
        return "\n".join(line for line in lines if line)


def _absolute(url, base):
    return safe_document_url(urllib.parse.urljoin(base, url.strip()))


def _source_base(item, revision):
    if item.get("_baseUrl"):
        return item["_baseUrl"]
    return "https://raw.githubusercontent.com/" + revision.repository + "/" + revision.commit + "/" + item["path"]


def _badge_reference(text, position):
    start = text.rfind("\n", 0, position) + 1
    end = text.find("\n", position)
    line = text[start:end if end >= 0 else len(text)]
    return bool(BADGE_WORD.search(line) or re.search(r"code[ -]?style|format(?:ter|ting) badge", line, re.I))


def _references(item, revision):
    text, base = item["content"], _source_base(item, revision)
    links, images = [], []
    for match in MARKDOWN_LINK.finditer(text):
        if not match[1] and _badge_reference(text, match.start()):
            continue
        try:
            url = _absolute(match[3], base)
        except DocumentError:
            continue
        if match[1]:
            images.append((url, match[2], text.count("\n", 0, match.start()) + 1))
        else:
            links.append((url, match[2]))
    if "<" in text and ">" in text:
        parser = _DocumentHTML()
        try:
            parser.feed(text)
        except Exception:
            parser = None
        if parser:
            for url, hint in parser.links:
                try:
                    links.append((_absolute(url, base), hint))
                except DocumentError:
                    pass
            for url, hint in parser.images:
                try:
                    images.append((_absolute(url, base), hint, 1))
                except DocumentError:
                    pass
    for match in re.finditer(r"(?m)^\s*\.\.\s+(?:image|figure)::\s*(\S+)", text):
        try:
            images.append((_absolute(match[1], base), match[1], text.count("\n", 0, match.start()) + 1))
        except DocumentError:
            pass
    for match in URL_PATTERN.finditer(text):
        if _badge_reference(text, match.start()):
            continue
        try:
            links.append((_absolute(match[0].rstrip(".,;:"), base), ""))
        except DocumentError:
            pass
    return links, images


def _documentation_link(url, hint, selected_repository):
    parsed = urllib.parse.urlsplit(url)
    path = parsed.path.lower()
    if BADGE_WORD.search(url) or PurePosixPath(path).suffix in IMAGE_SUFFIXES | {".svg", ".gif", ".pdf", ".fits", ".zip", ".gz"}:
        return False
    if parsed.hostname == "github.com":
        parts = parsed.path.strip("/").split("/")
        return (len(parts) == 2 or len(parts) >= 4 and parts[2] in {"tree", "blob", "commit"}) and "/".join(parts[:2]).lower() != selected_repository.lower()
    if parsed.hostname in {"raw.githubusercontent.com", "api.github.com", "pypi.org", "doi.org", "zenodo.org"}:
        return False
    return bool(re.search(r"readthedocs|(?:^|\.)docs?\.|documentation|getting.?started|quick.?start|tutorial|/docs?(?:/|$)|install|/api(?:/|$)", url + " " + hint, re.I))


def _priority(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.hostname == "github.com":
        return 1
    return 0 if "readthedocs" in parsed.hostname or parsed.hostname.startswith(("docs.", "doc.")) else 2


def _brand_candidate(url, hint, path, *, line=1, metadata=None):
    if not LOGO_WORD.search(hint + " " + urllib.parse.unquote(url)) or BADGE_WORD.search(hint + " " + url):
        return None
    if PurePosixPath(urllib.parse.urlsplit(url).path).suffix.lower() not in IMAGE_SUFFIXES:
        return None
    try:
        url = safe_document_url(url)
    except DocumentError:
        return None
    return {"kind": "public", "sourceUrl": url, "sourcePath": path, "description": hint[:160] or "Explicit source logo",
            "lineStart": line, **(metadata or {})}


def _text_document(raw):
    media = raw.get("mediaType", "")
    if media not in {"text/html", "application/xhtml+xml", "text/plain", "text/markdown", "text/x-rst", "application/octet-stream", ""}:
        raise DocumentError("unsupported_document_type")
    try:
        text = raw["body"].decode("utf-8")
    except UnicodeDecodeError:
        raise DocumentError("document_not_utf8") from None
    if "\0" in text:
        raise DocumentError("document_not_text")
    parser = None
    if media in {"text/html", "application/xhtml+xml"} or re.match(r"\s*<!doctype html|\s*<html", text, re.I):
        parser = _DocumentHTML()
        parser.feed(text)
        text = parser.text()
    encoded = text.encode()
    truncated = len(encoded) > MAX_DOCUMENT_TEXT
    text = encoded[:MAX_DOCUMENT_TEXT].decode("utf-8", errors="ignore")
    return text, parser, truncated


def _public_repository_document(reader, url, deadline):
    parts = urllib.parse.urlsplit(url).path.strip("/").split("/")
    if len(parts) < 2 or any(not re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in parts[:2]):
        raise DocumentError("unsupported_public_repository")
    repository = "/".join(parts[:2])
    ref = parts[3] if len(parts) >= 4 and parts[2] in {"tree", "commit", "blob"} else "HEAD"
    commit_response = reader.get("https://api.github.com/repos/" + repository + "/commits/" + urllib.parse.quote(ref, safe=""), 131072, deadline)
    try:
        commit = json.loads(commit_response["body"])["sha"]
    except (ValueError, KeyError, TypeError):
        raise DocumentError("linked_repository_revision_unavailable") from None
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise DocumentError("linked_repository_revision_unavailable")
    selected = "/".join(parts[4:]) if len(parts) > 4 and parts[2] == "blob" else "README.md"
    if not selected or any(part in {".", "..", ""} for part in selected.split("/")):
        raise DocumentError("unsupported_public_repository")
    raw_url = "https://raw.githubusercontent.com/" + repository + "/" + commit + "/" + selected
    raw = reader.get(raw_url, MAX_DOCUMENT_BYTES, deadline)
    raw["sourceUrl"] = "https://github.com/" + repository + "/blob/" + commit + "/" + selected
    raw["linkedRepositoryCommit"] = commit
    return raw


def collect_publication_context(source, revision, *, reader=None):
    """Return a new source bundle; original verified repository text is unchanged."""
    reader = reader or PublicDocumentReader()
    deadline = time.monotonic() + reader.deadline_seconds
    source = {**source, "files": [dict(item) for item in source["files"]]}
    candidates = [dict(item) for item in source.get("_brandingCandidates", [])]
    queue, seen, documents, warnings = [], set(), [], []
    for item in source["files"]:
        item.setdefault("sourceUrl", "https://github.com/" + revision.repository + "/blob/" + revision.commit + "/" + item["path"])
        name = PurePosixPath(item["path"]).name.lower()
        if not (name.startswith("readme") or name in {"pyproject.toml", "package.json", "setup.py", ".candiapl-repository-metadata.json"}):
            continue
        links, images = _references(item, revision)
        queue.extend((url, 0) for url, hint in links if _documentation_link(url, hint, revision.repository))
        for url, hint, line in images:
            candidate = _brand_candidate(url, hint, item["path"], line=line)
            if candidate:
                # Private repository assets are read only by the authorized blob reader.
                matching = next((existing for existing in candidates if existing["sourceUrl"] == url or existing.get("rawUrl") == url), None)
                if matching is None and not url.startswith("https://raw.githubusercontent.com/" + revision.repository + "/"):
                    candidates.append(candidate)
    queue = sorted(dict.fromkeys(queue), key=lambda item: (_priority(item[0]), item[0]))
    total = 0
    while queue and len(documents) < MAX_DOCUMENTS and total < MAX_TOTAL_TEXT and time.monotonic() < deadline:
        url, depth = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            raw = _public_repository_document(reader, url, deadline) if urllib.parse.urlsplit(url).hostname == "github.com" else reader.get(url, MAX_DOCUMENT_BYTES, deadline)
            text, parser, truncated = _text_document(raw)
            if not text.strip():
                continue
            remaining = MAX_TOTAL_TEXT - total
            if len(text.encode()) > remaining:
                text = text.encode()[:remaining].decode("utf-8", errors="ignore")
                truncated = True
            path = ".candiapl-linked-docs/" + str(len(documents) + 1) + ".txt"
            if any(item["path"] == path for item in source["files"]):
                raise DocumentError("generated_context_path_collision")
            record = {"path": path, "content": text, "sourceKind": "linked-document",
                      "sourceUrl": raw.get("sourceUrl", raw["url"]), "_baseUrl": raw["url"],
                      "sha256": hashlib.sha256(text.encode()).hexdigest(),
                      "rawSha256": hashlib.sha256(raw["body"]).hexdigest(),
                      "retrievedAt": datetime.now(timezone.utc).isoformat(), "truncated": truncated}
            if raw.get("linkedRepositoryCommit"):
                record["linkedRepositoryCommit"] = raw["linkedRepositoryCommit"]
            source["files"].append(record)
            documents.append({key: record[key] for key in ("path", "sourceUrl", "sha256", "rawSha256", "retrievedAt", "truncated")})
            total += len(text.encode())
            links, images = _references(record, revision)
            if parser:
                links += [(urllib.parse.urljoin(raw["url"], href), hint) for href, hint in parser.links]
                images += [(urllib.parse.urljoin(raw["url"], href), hint, 1) for href, hint in parser.images]
            for href, hint, line in images:
                candidate = _brand_candidate(href, hint, path, line=line)
                if candidate:
                    candidates.append(candidate)
            if depth < 2:
                for href, hint in links:
                    try:
                        href = safe_document_url(href)
                    except DocumentError:
                        continue
                    if depth >= 1 and urllib.parse.urlsplit(href).hostname != urllib.parse.urlsplit(raw["url"]).hostname:
                        continue
                    if href not in seen and _documentation_link(href, hint, revision.repository):
                        queue.append((href, depth + 1))
                queue.sort(key=lambda item: (_priority(item[0]), 0 if re.search(r"install|getting|quick|usage|api|reference", item[0], re.I) else 1, item[0]))
        except (DocumentError, ValueError, TypeError, KeyError):
            warnings.append("A linked documentation page could not be read within the public HTTPS, content or time limits; review uncovered facts.")
    unique = {}
    for item in candidates:
        unique.setdefault(item["sourceUrl"], item)
    candidates = list(unique.values())[:12]
    for index, item in enumerate(candidates, 1):
        item["id"] = "logo-" + str(index)
    source["_brandingCandidates"] = candidates
    source["documentsRead"] = len(documents)
    source["documents"] = [{**{key: value for key, value in row.items() if key != "sourceUrl"}, "url": row["sourceUrl"]} for row in documents]
    source["repositoryFilesRead"] = source["filesRead"]
    source["filesRead"] = len(source["files"])
    source["bytesRead"] += total
    source["coverage"] = "bounded immutable repository source plus explicitly linked public documentation"
    source["truncated"] = source["truncated"] or any(item["truncated"] for item in documents)
    source["_publicationWarnings"] = list(dict.fromkeys(warnings))[:2]
    if queue:
        source["_publicationWarnings"].append("Linked documentation coverage was bounded; unvisited pages and unsupported facts require review.")
    return source


def public_logo_asset(candidate, *, reader=None):
    reader = reader or PublicDocumentReader(deadline_seconds=12)
    raw = reader.get(candidate["sourceUrl"], MAX_LOGO_BYTES, time.monotonic() + reader.deadline_seconds)
    return logo_asset(raw["body"], candidate, raw["url"])


def logo_asset(raw, candidate, source_url=None):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_LOGO_BYTES:
        raise DocumentError("logo_size_limit")
    media = "image/png" if raw.startswith(b"\x89PNG\r\n\x1a\n") else "image/jpeg" if raw.startswith(b"\xff\xd8\xff") else "image/webp" if len(raw) >= 12 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP" else None
    if media is None:
        raise DocumentError("logo_format_not_supported")
    return {"sourceUrl": source_url or candidate["sourceUrl"], "sourcePath": candidate["sourcePath"],
            "mediaType": media, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
            "contentBase64": base64.b64encode(raw).decode()}
