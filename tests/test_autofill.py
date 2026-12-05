import asyncio
import base64
import copy
import hashlib
import json
import os
import shutil
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from trail.autofill import AutofillService, SuggestionCache, validate_suggestion
from trail.autofill_sources import AutofillError, GitHubSourceReader, SourceRevision, source_revision
from trail.autofill_provider import CopilotProvider, ProviderResult
from trail.metadata import ValidationError
from trail.service import create_app


REQUEST = {"schemaVersion": 1, "repository": "owner/repo", "commit": "a" * 40}


def suggestion():
    return {"inputs": [{"name": "value", "type": "number"}], "outputs": [{"name": "result", "type": "number"}], "invocation": {"mode": "json"}, "evidence": [{"direction": "input", "name": "value", "path": "main.py", "lineStart": 1, "lineEnd": 1, "confidence": "high"}], "warnings": []}


class SourceFixture:
    def __init__(self):
        self.calls = 0
        self.allow_cached = True

    def authorize_cached(self, revision, value):
        if not self.allow_cached:
            raise AutofillError("repository_not_authorized", "Private repository analysis is not authorized", 403)

    def read(self, revision):
        self.calls += 1
        return {**revision.public(), "private": False, "files": [{"path": "main.py", "gitBlob": "b" * 40, "content": "def example(value): return value\n"}], "filesRead": 1, "bytesRead": 33, "truncated": False}


class ProviderFixture:
    def __init__(self, model="fixture-model"):
        self.model, self.calls, self.fail = model, 0, False
        self.started, self.release = asyncio.Event(), asyncio.Event()
        self.release.set()

    def cache_identity(self):
        return {"name": "fixture", "model": self.model, "effort": "instant"}

    def status(self):
        return {"available": True, **self.cache_identity()}

    async def suggest(self, context):
        self.calls += 1
        self.started.set()
        await self.release.wait()
        if self.fail:
            raise RuntimeError("Bearer a-secret-that-must-never-be-returned")
        return suggestion()


class AutofillCacheTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.provider, self.source = ProviderFixture(), SourceFixture()
        self.service = AutofillService(Path(self.temp.name), self.provider, source_reader=self.source)

    async def asyncTearDown(self):
        self.provider.release.set()
        await self.service.close()
        self.temp.cleanup()

    async def test_repeat_revision_reuses_verified_suggestion_and_not_source_body(self):
        first = await self.service.analyze("owner", REQUEST, "owner/repo")
        first["suggestion"]["inputs"][0]["type"] = "any"
        second = await self.service.analyze("owner", REQUEST, "owner/repo")
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(second["suggestion"]["inputs"][0]["type"], "number")
        self.assertEqual((self.provider.calls, self.source.calls), (1, 1))
        with self.service.cache.connect() as db:
            stored = db.execute("SELECT payload FROM suggestions").fetchone()[0]
        self.assertNotIn("def example", stored)

    async def test_owner_revision_subdirectory_and_model_are_separate(self):
        for owner, request in [("one", REQUEST), ("two", REQUEST), ("one", {**REQUEST, "commit": "b" * 40}), ("one", {**REQUEST, "subdirectory": "src"})]:
            await self.service.analyze(owner, request, "owner/repo")
        self.assertEqual(self.provider.calls, 4)
        other = ProviderFixture("another-fixture-model")
        service = AutofillService(Path(self.temp.name), other, source_reader=self.source)
        await service.analyze("one", REQUEST, "owner/repo")
        await service.close()
        self.assertEqual(other.calls, 1)

    async def test_duplicate_concurrency_and_cancelled_consumer_do_not_rerun(self):
        self.provider.release.clear()
        first = asyncio.create_task(self.service.analyze("owner", REQUEST, "owner/repo"))
        await self.provider.started.wait()
        second = asyncio.create_task(self.service.analyze("owner", REQUEST, "owner/repo"))
        await asyncio.sleep(0)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        self.provider.release.set()
        result = await second
        self.assertTrue(result["cached"])
        self.assertEqual((self.source.calls, self.provider.calls), (1, 1))

    async def test_failed_analysis_is_redacted_and_can_retry(self):
        self.provider.fail = True
        with self.assertRaises(AutofillError) as error:
            await self.service.analyze("owner", REQUEST, "owner/repo")
        self.assertNotIn("secret", str(error.exception))
        self.provider.fail = False
        await asyncio.sleep(0)
        result = await self.service.analyze("owner", REQUEST, "owner/repo")
        self.assertFalse(result["cached"])
        self.assertEqual(self.provider.calls, 2)

    async def test_busy_bound_and_cached_private_policy_are_enforced(self):
        self.service._max_pending = 1
        self.provider.release.clear()
        first = asyncio.create_task(self.service.analyze("owner", REQUEST, "owner/repo"))
        await self.provider.started.wait()
        with self.assertRaises(AutofillError) as error:
            await self.service.analyze("other", REQUEST, "owner/repo")
        self.assertEqual(error.exception.status, 429)
        self.provider.release.set()
        await first
        self.source.allow_cached = False
        with self.assertRaises(AutofillError) as error:
            await self.service.analyze("owner", REQUEST, "owner/repo")
        self.assertEqual(error.exception.status, 403)

    async def test_gateway_binding_is_required_even_for_cache_hits(self):
        await self.service.analyze("owner", REQUEST, "owner/repo")
        for binding in (None, "someone/else"):
            with self.subTest(binding=binding), self.assertRaises(AutofillError):
                await self.service.analyze("owner", REQUEST, binding)


class SourceReaderTests(unittest.TestCase):
    def fixture(self, *, private=False, tamper=False, extra=()):
        text = b"raise RuntimeError('source must never execute')\n"
        blob_sha = hashlib.sha1(b"blob " + str(len(text)).encode() + b"\0" + text).hexdigest()
        paths, secrets = [], []
        def fetch(path, token):
            paths.append(path); secrets.append(token)
            if path == "/repos/owner/repo":
                if private and not token:
                    raise urllib.error.HTTPError(path, 404, "Not Found", {}, None)
                return {"private": private}
            if "/git/commits/" in path:
                return {"sha": "a" * 40, "tree": {"sha": "c" * 40}}
            if "/git/trees/" in path:
                return {"sha": "c" * 40, "truncated": False, "tree": [{"path": "main.py", "type": "blob", "mode": "100644", "size": len(text), "sha": blob_sha}, *extra]}
            return {"sha": blob_sha, "encoding": "base64", "content": base64.b64encode(text + (b"bad" if tamper else b"")).decode()}
        return fetch, paths, secrets

    def test_public_source_is_anonymous_immutable_and_inert(self):
        fetch, paths, secrets = self.fixture()
        reader = GitHubSourceReader(private_repositories=["owner/repo"], repository_token="separate-read-credential", fetch=fetch)
        source = reader.read(SourceRevision("owner/repo", "a" * 40))
        self.assertIn("must never execute", source["files"][0]["content"])
        self.assertTrue(all(not value for value in secrets))
        self.assertEqual(source["filesRead"], 1)

    def test_private_source_requires_both_explicit_scope_and_separate_credential(self):
        for names, token in [((), "reader"), (["owner/repo"], "")]:
            fetch, _, _ = self.fixture(private=True)
            with self.subTest(names=names, token=bool(token)), self.assertRaises(AutofillError):
                GitHubSourceReader(private_repositories=names, repository_token=token, fetch=fetch).read(SourceRevision("owner/repo", "a" * 40))
        fetch, _, secrets = self.fixture(private=True)
        result = GitHubSourceReader(private_repositories=["owner/repo"], repository_token="separate-reader", fetch=fetch).read(SourceRevision("owner/repo", "a" * 40))
        self.assertTrue(result["private"])
        self.assertEqual(secrets[0], "")
        self.assertTrue(all(value == "separate-reader" for value in secrets[1:]))

    def test_secret_symlink_data_and_oversized_source_are_excluded(self):
        extras = [{"path": name, "type": "blob", "mode": mode, "size": size, "sha": "d" * 40} for name, mode, size in [(".env", "100644", 1), ("credentials.py", "100644", 1), (".secrets/client.py", "100644", 1), ("config/credentials/main.py", "100644", 1), ("src/api-tokens/client.py", "100644", 1), ("data/stars.py", "100644", 1), ("link.py", "120000", 1), ("large.py", "100644", 100000)]]
        fetch, paths, _ = self.fixture(extra=extras)
        result = GitHubSourceReader(fetch=fetch).read(SourceRevision("owner/repo", "a" * 40))
        self.assertEqual(result["filesRead"], 1)
        self.assertTrue(result["truncated"])
        self.assertFalse(any("d" * 40 in path for path in paths))
        self.assertTrue(GitHubSourceReader._eligible("config/runtime.py", ""))

    def test_astronomy_and_shell_source_languages_remain_inert_text(self):
        content = b"raise RuntimeError('source must never execute')\n"
        blob = hashlib.sha1(b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest()
        names = ["tool.m", "tool.pro", "tool.f95", "tool.f03", "tool.f08", "tool.ps1", "tool.R"]
        extra = [{"path": name, "type": "blob", "mode": "100644", "size": len(content), "sha": blob} for name in names]
        fetch, _, _ = self.fixture(extra=extra)
        result = GitHubSourceReader(fetch=fetch).read(SourceRevision("owner/repo", "a" * 40))
        self.assertEqual({item["path"] for item in result["files"]}, {"main.py", *names})
        self.assertTrue(all(item["content"] == content.decode() for item in result["files"]))

    def test_changed_blob_and_mutable_ref_are_rejected(self):
        fetch, _, _ = self.fixture(tamper=True)
        with self.assertRaises(AutofillError) as error:
            GitHubSourceReader(fetch=fetch).read(SourceRevision("owner/repo", "a" * 40))
        self.assertEqual(error.exception.code, "source_integrity")
        for altered in [{**REQUEST, "commit": "main"}, {**REQUEST, "repository": "https://github.com/owner/repo"}, {**REQUEST, "subdirectory": "../secret"}]:
            with self.subTest(request=altered), self.assertRaises(ValidationError):
                source_revision(altered, "owner/repo")

    def test_model_cannot_add_execution_or_invent_evidence(self):
        source = SourceFixture().read(SourceRevision("owner/repo", "a" * 40))
        for mutation in (lambda value: value.update(command="rm -rf /"), lambda value: value["evidence"][0].update(path="unseen.py"), lambda value: value["evidence"][0].update(lineEnd=1000), lambda value: value["inputs"][0].update(importPath="os.system")):
            raw = suggestion(); mutation(raw)
            with self.assertRaises(ValidationError):
                validate_suggestion(raw, source)

    def test_streaming_metadata_cannot_reset_the_cumulative_source_budget(self):
        class Response:
            def __init__(self):
                self.calls = 0
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def read1(self, maximum):
                self.calls += 1
                self.maximum = maximum
                return b"x"
        response = Response()
        with patch("trail.autofill_sources.urllib.request.build_opener") as opener, patch("trail.autofill_sources.time.monotonic", side_effect=[0, 1, 46]):
            opener.return_value.open.return_value = response
            with self.assertRaises(AutofillError) as error:
                GitHubSourceReader()._json("/repos/owner/repo", "", 45)
        self.assertEqual(error.exception.code, "source_timeout")
        self.assertEqual(response.calls, 1)
        self.assertEqual(response.maximum, 65536)

    def test_persistent_cache_is_bounded_and_owner_scoped(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = SuggestionCache(Path(directory), max_entries=2)
            for index in range(3):
                cache.put("owner", str(index), {"value": index})
            self.assertIsNone(cache.get("other", "2"))
            self.assertIsNone(cache.get("owner", "0"))
            self.assertEqual(cache.get("owner", "2"), {"value": 2})


class AutofillGatewayTests(unittest.TestCase):
    def test_gateway_owner_and_repository_binding_survive_http_and_cache_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            provider, source = ProviderFixture(), SourceFixture()
            service = AutofillService(Path(directory), provider, source_reader=source)
            app = create_app(root=Path(directory), token="a" * 40, start_workers=False, autofill=service)
            headers = {"Authorization": "Bearer " + "a" * 40, "x-candiapl-issuer": "issuer", "x-candiapl-subject": "owner", "x-candiapl-repository": "owner/repo"}
            with TestClient(app) as client:
                self.assertEqual(client.get("/api/autofill/status").status_code, 401)
                self.assertEqual(client.post("/api/autofill", json=REQUEST).status_code, 401)
                self.assertEqual(client.get("/api/autofill/status", headers=headers).status_code, 200)
                self.assertEqual(provider.calls, 0)
                first = client.post("/api/autofill", json=REQUEST, headers=headers)
                self.assertEqual(first.status_code, 200)
                self.assertTrue(first.json()["reviewRequired"])
                self.assertFalse(first.json()["cached"])
                second = client.post("/api/autofill", json=REQUEST, headers=headers)
                self.assertTrue(second.json()["cached"])
                wrong = client.post("/api/autofill", json=REQUEST, headers={**headers, "x-candiapl-repository": "other/repo"})
                self.assertEqual(wrong.status_code, 403)
                other = client.post("/api/autofill", json=REQUEST, headers={**headers, "x-candiapl-subject": "other"})
                self.assertFalse(other.json()["cached"])
                self.assertEqual(provider.calls, 2)
                self.assertNotIn("def example", first.text)


@unittest.skipUnless(shutil.which("node"), "Node is required for the fixed SDK process helper")
class ProviderProcessTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_fixed_helper_executes_with_private_cwd_and_minimal_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            helper = Path(directory) / "fixture.mjs"
            helper.write_text("let s='';for await(const c of process.stdin)s+=c;const r=JSON.parse(s);process.stdout.write(JSON.stringify({ok:true,suggestion:{inputs:[],outputs:[],invocation:{mode:'unknown'},evidence:[],warnings:[]},observation:{cwd:process.cwd(),hasCopilot:!!process.env.TRAIL_COPILOT_TOKEN,hasRepo:!!process.env.TRAIL_AUTOFILL_REPOSITORY_TOKEN,hasApi:!!process.env.TRAIL_API_TOKEN,literal:r.context.files[0].content}}));")
            provider = CopilotProvider(token="fixture-copilot", helper=helper)
            with patch.dict(os.environ, {"TRAIL_AUTOFILL_REPOSITORY_TOKEN": "fixture-repo", "TRAIL_API_TOKEN": "fixture-api"}):
                value = await provider.suggest({"files": [{"path": "untrusted.py", "content": "__import__('os').system('never executed')"}]})
            self.assertIsInstance(value, ProviderResult)
            self.assertTrue(value.observation["hasCopilot"])
            self.assertFalse(value.observation["hasRepo"])
            self.assertFalse(value.observation["hasApi"])
            self.assertIn("never executed", value.observation["literal"])
            self.assertNotEqual(value.observation["cwd"], directory)
            self.assertFalse(Path(value.observation["cwd"]).exists())
            self.assertEqual(provider.cache_identity()["requestedMode"], "instant")
            self.assertEqual(provider.cache_identity()["effort"], "none")

    async def test_helper_errors_and_stderr_do_not_leak_and_timeout_is_bounded(self):
        with tempfile.TemporaryDirectory() as directory:
            helper = Path(directory) / "fixture.mjs"
            helper.write_text("process.stderr.write('Bearer fixture-secret');process.stdout.write(JSON.stringify({ok:false,code:'unexpected',message:'Bearer fixture-secret'}));")
            provider = CopilotProvider(token="fixture", helper=helper)
            with self.assertRaises(AutofillError) as error:
                await provider.suggest({"files": []})
            self.assertNotIn("fixture-secret", str(error.exception))
            helper.write_text("setInterval(()=>{},1000);")
            provider._timeouts["suggest"] = 0.05
            with self.assertRaises(AutofillError) as error:
                await provider.suggest({"files": []})
            self.assertEqual(error.exception.code, "provider_timeout")


if __name__ == "__main__":
    unittest.main()
