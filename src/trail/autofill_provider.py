"""Fixed official SDK helper; no analyzed repository is used as a process cwd."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import signal
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .autofill_sources import AutofillError, configured_secret
from .autofill_diagnostics import safe_provider_observation


@dataclass(frozen=True)
class ProviderResult:
    suggestion: dict
    observation: dict


class CopilotProvider:
    def __init__(self, *, token="", model="gpt-6-luna", effort="none", helper=None, node=None):
        self._token, self.model, self.effort = token, model, effort
        self.helper = Path(helper) if helper else Path(__file__).parent / "copilot" / "helper.mjs"
        self.node = node or shutil.which("node")
        self._availability = None
        self._checked_at = 0
        self._checking = None
        self._timeouts = {"suggest": 120, "status": 45}

    def cache_identity(self):
        return {"name": "github-copilot", "sdkVersion": "1.0.14", "model": self.model, "requestedMode": "instant", "effort": self.effort}

    def status(self):
        configured = bool(self._token and self.node and self.helper.is_file())
        result = {"provider": "github-copilot", "model": self.model, "requestedMode": "instant", "effort": self.effort, "available": configured, "verified": False}
        if not configured:
            result["reason"] = "Copilot runtime credential and installed SDK helper are required"
        if self._availability is not None and time.monotonic() - self._checked_at < 300:
            result.update(self._availability, verified=True)
        return result

    async def availability(self):
        if not self.status()["available"] and self._availability is None:
            return self.status()
        if self._availability is not None and time.monotonic() - self._checked_at < 300:
            return self.status()
        if self._checking is None:
            self._checking = asyncio.create_task(self._invoke("status"))
        task = self._checking
        try:
            value = await asyncio.shield(task)
            self._availability = {key: value[key] for key in ("available", "reason", "code") if key in value}
            self._checked_at = time.monotonic()
        except AutofillError as exc:
            self._availability = {"available": False, "reason": exc.message, "code": exc.code}
            self._checked_at = time.monotonic()
        except (asyncio.TimeoutError, OSError):
            self._availability = {"available": False, "reason": "Copilot availability could not be verified", "code": "provider_unavailable"}
            self._checked_at = time.monotonic()
        finally:
            if task.done() and self._checking is task:
                self._checking = None
        return self.status()

    async def _invoke(self, mode, context=None):
        if not self._token or not self.node or not self.helper.is_file():
            raise AutofillError("provider_unavailable", "Copilot runtime credential and installed SDK helper are required")
        payload = json.dumps({"mode": mode, "model": self.model, "effort": self.effort, **({"context": context} if context is not None else {})}, allow_nan=False).encode()
        if len(payload) > 1_048_576:
            raise AutofillError("context_too_large", "Static analysis context exceeds the supported bound", 422)
        allowed_env = {"PATH", "Path", "SystemRoot", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "SSL_CERT_FILE"}
        environment = {name: value for name, value in os.environ.items() if name in allowed_env}
        environment["TRAIL_COPILOT_TOKEN"] = self._token
        with tempfile.TemporaryDirectory(prefix="trail-autofill-") as directory:
            process = await asyncio.create_subprocess_exec(self.node, str(self.helper.resolve()), cwd=directory, env=environment, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, start_new_session=os.name == "posix")
            async def output(stream, maximum, *, retain):
                chunks, size = [], 0
                while chunk := await stream.read(16384):
                    size += len(chunk)
                    if size > maximum:
                        raise AutofillError("provider_output_limit", "Copilot exceeded its bounded response limit", 502)
                    if retain:
                        chunks.append(chunk)
                return b"".join(chunks)
            async def communicate():
                process.stdin.write(payload)
                await process.stdin.drain()
                process.stdin.close()
                stdout, _ = await asyncio.gather(output(process.stdout, 262144, retain=True), output(process.stderr, 65536, retain=False))
                await process.wait()
                return stdout
            try:
                stdout = await asyncio.wait_for(communicate(), timeout=self._timeouts[mode])
            except BaseException:
                if process.returncode is None:
                    if os.name == "posix":
                        try:
                            os.killpg(process.pid, signal.SIGTERM)
                        except ProcessLookupError:
                            pass
                    else:
                        process.terminate()
                    try:
                        await asyncio.wait_for(process.wait(), 3)
                    except asyncio.TimeoutError:
                        if os.name == "posix":
                            try:
                                os.killpg(process.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                        else:
                            process.kill()
                        await process.wait()
                raise
        try:
            value = json.loads(stdout)
        except (ValueError, UnicodeDecodeError):
            raise AutofillError("provider_invalid_response", "Copilot returned an invalid helper response", 502) from None
        observation = safe_provider_observation(value.get("observation")) if isinstance(value, dict) else None
        if mode == "suggest" and observation is not None:
            logging.getLogger("uvicorn.error").info("Auto-fill provider context %s", json.dumps(observation, sort_keys=True))
        if not isinstance(value, dict) or not value.get("ok"):
            # Only a small fixed helper error vocabulary crosses this boundary.
            messages = {"model_unavailable": "The requested model is not enabled for this Copilot account", "effort_unavailable": "The requested reasoning effort is not advertised for this Copilot model", "effort_mismatch": "Copilot reported a different reasoning effort", "suggestion_invalid": "Copilot could not produce a verified suggestion", "provider_timeout": "Copilot exceeded its operation timeout"}
            code = value.get("code") if isinstance(value, dict) else None
            code = code if code in messages else "provider_failed"
            phases = {"input", "runtime", "sdkImport", "client", "start", "models", "createSession", "send", "response"}
            categories = {"sdk_failure", "controlled_failure", "filesystem_permission", "missing_file_or_executable", "network", "runtime_environment", "authentication", "sdk_runtime", "configuration_or_protocol", "timeout", "response_missing", "response_too_large", "response_invalid_json", "context_missing", "context_changed", "context_truncated"}
            phase = value.get("phase") if isinstance(value, dict) else None
            category = value.get("category") if isinstance(value, dict) else None
            diagnostic = {"stage": "helper", "phase": phase if isinstance(phase, str) and phase in phases else "runtime",
                          "category": category if isinstance(category, str) and category in categories else "sdk_failure"}
            message = messages.get(code, "Copilot could not complete this analysis")
            error = AutofillError(code, message + f" ({diagnostic['category']} at {diagnostic['phase']})", 502)
            error.diagnostic = diagnostic
            raise error
        return value

    async def suggest(self, context):
        try:
            value = await self._invoke("suggest", context)
            return ProviderResult(value["suggestion"], value.get("observation", {}))
        except asyncio.TimeoutError:
            raise AutofillError("provider_timeout", "Copilot exceeded its bounded analysis timeout", 504) from None

    async def close(self):
        if self._checking is not None:
            await asyncio.gather(self._checking, return_exceptions=True)


def configured_provider():
    return CopilotProvider(token=configured_secret("TRAIL_COPILOT_TOKEN"), model=os.environ.get("TRAIL_COPILOT_MODEL", "gpt-6-luna"), effort=os.environ.get("TRAIL_COPILOT_EFFORT", "none"), helper=os.environ.get("TRAIL_COPILOT_HELPER") or None)
