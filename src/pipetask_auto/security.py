"""Security boundaries shared by the API and trusted worker adapters."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from .metadata import ValidationError, json_data


def owner_key(issuer: str, subject: str) -> str:
    if not issuer or not subject or len(issuer) > 512 or len(subject) > 512 or any(ord(c) < 32 for c in issuer + subject):
        raise ValidationError("A bounded authenticated issuer and subject are required")
    return hashlib.sha256((issuer + "\0" + subject).encode()).hexdigest()


def authenticated_owner(authorization: str | None, issuer: str | None, subject: str | None, token: str) -> str:
    if len(token) < 32:
        raise RuntimeError("PIPETASK_API_TOKEN must contain at least 32 characters")
    candidate = authorization.removeprefix("Bearer ") if authorization and authorization.startswith("Bearer ") else ""
    if not hmac.compare_digest(candidate.encode(), token.encode()):
        raise PermissionError("Authentication required")
    return owner_key(issuer or "", subject or "")


def within(root: Path, relative: str, *, must_exist: bool = True) -> Path:
    if not isinstance(relative, str) or "\x00" in relative or "\\" in relative or relative.startswith("/"):
        raise ValidationError("Artifact path must be relative")
    parts = Path(relative).parts
    if not parts or any(part in (".", "..") for part in parts) or ":" in relative:
        raise ValidationError("Artifact path is invalid")
    root = root.resolve()
    result = root.joinpath(*parts)
    # Reject every symlink component, including those that resolve inside the root.
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise ValidationError("Symlink artifacts are not supported")
    resolved = result.resolve(strict=must_exist)
    if not resolved.is_relative_to(root) or resolved == root:
        raise ValidationError("Artifact path escapes its job")
    return resolved


def private_json(path: Path, value: Any) -> None:
    json_data(value, max_bytes=4_194_304)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + secrets.token_hex(8) + ".tmp")
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, allow_nan=False, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValidationError("Upstream redirects are forbidden")


def upstream_json(base_url: str, path: str, *, token: str, owner_headers: dict[str, str], body: Any = None, method: str = "GET", timeout: int = 30) -> Any:
    """Only server-configured origins; no redirects that could forward a credential."""
    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise RuntimeError("Invalid configured upstream URL")
    if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError("Nonlocal upstreams require HTTPS")
    if not path.startswith("/") or path.startswith("//") or ".." in path.split("/") or "#" in path:
        raise ValidationError("Invalid upstream API path")
    data = None if body is None else json.dumps(json_data(body), allow_nan=False).encode()
    request = urllib.request.Request(base_url.rstrip("/") + path, data=data, method=method, headers={"Authorization": f"Bearer {token}", "Accept": "application/json", "Content-Type": "application/json", **owner_headers})
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout) as response:
        payload = response.read(4_194_305)
        if len(payload) > 4_194_304:
            raise ValidationError("Upstream JSON response is too large")
        return json.loads(payload)


def public_error(exc: BaseException) -> str:
    # Remote responses and process logs may include URLs or credentials: never echo them.
    if isinstance(exc, (ValidationError, FileNotFoundError)):
        message = str(exc)
        if len(message) <= 240 and not re.search(r"https?://|Bearer |token|secret|password", message, re.I):
            return message
    return "The pipeline step failed; consult the private worker log using the job ID."
