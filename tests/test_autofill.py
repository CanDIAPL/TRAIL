import asyncio
import base64
import copy
import hashlib
import json
import os
import shutil
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from trail.autofill import AutofillService, SuggestionCache, numbered_source_files, validate_suggestion
from trail.autofill_sources import AutofillError, GitHubSourceReader, GitHubSourceAccess, SourceAuthorization, SourceRevision, github_source_access, source_revision
from trail.autofill_provider import CopilotProvider, ProviderResult
from trail.metadata import IDENTIFIER, RESERVED, ValidationError, variable
from trail.service import create_app


REQUEST = {"schemaVersion": 1, "repository": "owner/repo", "commit": "a" * 40}


def suggestion():
    return {"inputs": [{"name": "value", "type": "number"}], "outputs": [{"name": "result", "type": "number"}], "invocation": {"mode": "json"}, "evidence": [{"direction": "input", "name": "value", "path": "main.py", "lineStart": 1, "lineEnd": 1, "confidence": "high"}], "warnings": []}


class SourceFixture:
    def __init__(self):
        self.calls = 0
        self.allow_cached = True

    def for_access(self, access):
        if access is not None:
            raise AssertionError("Public source fixture does not accept credentials")
        return self

    def authorize(self, revision):
        if not self.allow_cached:
            raise AutofillError("repository_not_authorized", "Private repository analysis is not authorized", 403)
        return SourceAuthorization(revision, 7, False, "c" * 40, time.monotonic() + 45, self)

    def read(self, revision, authorization=None):
        self.calls += 1
        return {**revision.public(), "repositoryId": 7, "private": False, "files": [{"path": "main.py", "gitBlob": "b" * 40, "content": "def example(value): return value\n"}], "filesRead": 1, "bytesRead": 33, "truncated": False}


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

    async def test_inference_contract_renews_old_revision_once_then_reuses(self):
        with patch("trail.autofill.PROMPT_VERSION", "trail-port-autofill-v1"):
            old = await self.service.analyze("owner", REQUEST, "owner/repo")
        self.assertFalse(old["cached"])
        current = await self.service.analyze("owner", REQUEST, "owner/repo")
        repeated = await self.service.analyze("owner", REQUEST, "owner/repo")
        self.assertFalse(current["cached"])
        self.assertTrue(repeated["cached"])
        self.assertEqual(current["inferenceContract"], "trail-port-autofill-strict-arrays-v3")
        self.assertEqual(repeated["inferenceContract"], current["inferenceContract"])
        self.assertEqual((self.provider.calls, self.source.calls), (2, 2))
        with self.service.cache.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM suggestions").fetchone()[0], 2)

    async def test_typed_suggestion_preserves_items_precision_and_one_list(self):
        raw = suggestion()
        raw["inputs"][0].update(type="array", cardinality="one", nestedSchema={"type": "array", "items": {"type": "string"}})
        raw["outputs"][0].update(type="array", nestedSchema={"type": "array", "items": {"type": "number", "x-trail": {"dtype": "float64"}}})
        with patch.object(self.provider, "suggest", return_value=raw):
            result = await self.service.analyze("owner", REQUEST, "owner/repo")
        self.assertEqual(result["suggestion"]["inputs"][0]["cardinality"], "one")
        self.assertEqual(result["suggestion"]["inputs"][0]["nestedSchema"], raw["inputs"][0]["nestedSchema"])
        self.assertEqual(result["suggestion"]["outputs"][0]["nestedSchema"], raw["outputs"][0]["nestedSchema"])

    async def test_model_gets_actual_name_constraints_and_alias_keeps_source_flag(self):
        raw = suggestion()
        raw["inputs"][0].update(name="config_file", type="file", description="Path passed to the original --config flag")
        raw["evidence"][0]["name"] = "config_file"
        with patch.object(self.provider, "suggest", return_value=raw) as suggest:
            result = await self.service.analyze("owner", REQUEST, "owner/repo")
        names = suggest.await_args.args[0]["portNames"]
        self.assertEqual(names["pattern"], IDENTIFIER.pattern)
        self.assertTrue(RESERVED.issubset(names["reserved"]))
        self.assertIn("class", names["reserved"])
        with self.assertRaises(ValidationError):
            variable({"name": "config", "type": "file"}, "input")
        selected = result["suggestion"]["inputs"][0]
        self.assertEqual(selected["name"], "config_file")
        self.assertIn("--config", selected["description"])

    async def test_numbered_context_preserves_original_source_and_citation_bounds(self):
        source = self.source.read(source_revision(REQUEST, "owner/repo"))
        original = "\n99|source text\r\n\nlast line\n"
        source["files"][0]["content"] = original
        unchanged = copy.deepcopy(source)
        raw = suggestion(); raw["evidence"][0].update(lineStart=2, lineEnd=5)
        with patch.object(self.source, "read", return_value=source), patch.object(self.provider, "suggest", return_value=raw) as suggest:
            result = await self.service.analyze("owner", REQUEST, "owner/repo")
        supplied = suggest.await_args.args[0]["files"][0]
        self.assertNotIn("content", supplied)
        self.assertEqual(supplied["gitBlob"], source["files"][0]["gitBlob"])
        self.assertEqual(supplied["lineCount"], original.count("\n") + 1)
        lines = supplied["numberedContent"].split("\n")
        self.assertEqual([line.split("|", 1)[0] for line in lines], ["1", "2", "3", "4", "5"])
        self.assertEqual("\n".join(line.split("|", 1)[1] for line in lines), original)
        self.assertEqual(source, unchanged)
        self.assertEqual(result["evidence"][0]["lineEnd"], 5)
        raw["evidence"][0]["lineEnd"] = 6
        with self.assertRaises(ValidationError):
            validate_suggestion(raw, source)

    async def test_invalid_suggestion_has_safe_category_location_and_is_not_cached(self):
        cases = []
        value = suggestion(); value["inputs"][0]["name"] = "config"
        cases.append((value, "port_identifier", "inputs[0].name"))
        value = suggestion(); value["inputs"][0]["private-source-secret"] = "Bearer fixture-secret"
        cases.append((value, "unsupported_port_field", "inputs[0]"))
        value = suggestion(); value["inputs"][0].update(type="file", nestedSchema={"type": "string", "x-trail": {"dtype": "float64"}})
        cases.append((value, "schema_contract", "inputs[0].nestedSchema"))
        value = suggestion(); value["evidence"][0]["path"] = "private-source-secret"
        cases.append((value, "evidence_reference", "evidence[0]"))
        value = suggestion(); value["invocation"]["command"] = "Bearer fixture-secret"
        cases.append((value, "invocation_shape", "invocation"))
        value = suggestion(); value["inputs"][0]["defaultValue"] = float("nan")
        cases.append((value, "data_bounds", "$"))
        for index, (raw, category, location) in enumerate(cases):
            with self.subTest(category=category), patch.object(self.provider, "suggest", return_value=raw):
                with self.assertRaises(AutofillError) as error:
                    await self.service.analyze("owner-" + str(index), REQUEST, "owner/repo")
                self.assertEqual(error.exception.code, "suggestion_invalid")
                self.assertEqual(error.exception.diagnostic, {"stage": "validation", "category": category, "location": location})
                self.assertIn(location, error.exception.message)
                self.assertNotIn("fixture-secret", str(error.exception))
                self.assertNotIn("private-source-secret", json.dumps(error.exception.diagnostic))
        with self.service.cache.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM suggestions").fetchone()[0], 0)

    async def test_incomplete_array_suggestion_is_omitted_with_useful_partial_result(self):
        raw = suggestion()
        raw["inputs"].append({"name": "unknownPixels", "type": "array"})
        raw["evidence"].append({"direction": "input", "name": "unknownPixels", "path": "main.py", "lineStart": 1, "lineEnd": 1, "confidence": "low"})
        with patch.object(self.provider, "suggest", return_value=raw):
            result = await self.service.analyze("owner", REQUEST, "owner/repo")
        self.assertEqual([port["name"] for port in result["suggestion"]["inputs"]], ["value"])
        self.assertEqual([port["name"] for port in result["suggestion"]["outputs"]], ["result"])
        self.assertEqual([item["name"] for item in result["evidence"]], ["value"])
        self.assertTrue(any("unknownPixels" in warning and "omitted" in warning.lower() for warning in result["warnings"]))
        repeated = await self.service.analyze("owner", REQUEST, "owner/repo")
        self.assertTrue(repeated["cached"])
        self.assertEqual(repeated["suggestion"], result["suggestion"])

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
                return {"id": 7, "full_name": "Owner/Repo", "private": private}
            if "/git/commits/" in path:
                return {"sha": "a" * 40, "tree": {"sha": "c" * 40}}
            if "/git/trees/" in path:
                return {"sha": "c" * 40, "truncated": False, "tree": [{"path": "main.py", "type": "blob", "mode": "100644", "size": len(text), "sha": blob_sha}, *extra]}
            return {"sha": blob_sha, "encoding": "base64", "content": base64.b64encode(text + (b"bad" if tamper else b"")).decode()}
        return fetch, paths, secrets

    def test_public_source_is_anonymous_immutable_and_inert(self):
        fetch, paths, secrets = self.fixture()
        reader = GitHubSourceReader(fetch=fetch)
        source = reader.read(SourceRevision("owner/repo", "a" * 40))
        self.assertIn("must never execute", source["files"][0]["content"])
        self.assertTrue(all(not value for value in secrets))
        self.assertEqual(source["filesRead"], 1)

    def test_private_source_requires_request_token_and_bound_repository_id(self):
        for access in (None, GitHubSourceAccess(8, "reader")):
            fetch, _, _ = self.fixture(private=True)
            with self.subTest(access=access), self.assertRaises(AutofillError):
                GitHubSourceReader(access=access, fetch=fetch).read(SourceRevision("owner/repo", "a" * 40))
        fetch, _, secrets = self.fixture(private=True)
        result = GitHubSourceReader(access=GitHubSourceAccess(7, "separate-reader"), fetch=fetch).read(SourceRevision("owner/repo", "a" * 40))
        self.assertTrue(result["private"])
        self.assertEqual(result["repositoryId"], 7)
        self.assertTrue(all(value == "separate-reader" for value in secrets))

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
    def test_invalid_port_message_is_actionable_without_echoing_source_values(self):
        with tempfile.TemporaryDirectory() as directory:
            provider, source = ProviderFixture(), SourceFixture()
            raw = suggestion(); raw["inputs"][0]["private-source-secret"] = "Bearer fixture-secret"
            service = AutofillService(Path(directory), provider, source_reader=source)
            app = create_app(root=Path(directory), token="a" * 40, start_workers=False, autofill=service)
            headers = {"Authorization": "Bearer " + "a" * 40, "x-candiapl-issuer": "issuer", "x-candiapl-subject": "owner", "x-candiapl-repository": "owner/repo"}
            with patch.object(provider, "suggest", return_value=raw), TestClient(app) as client:
                response = client.post("/api/autofill", json=REQUEST, headers=headers)
            self.assertEqual(response.status_code, 502)
            self.assertEqual(response.json()["code"], "suggestion_invalid")
            self.assertIn("unsupported_port_field at inputs[0]", response.json()["error"])
            self.assertNotIn("fixture-secret", response.text)
            self.assertNotIn("private-source-secret", response.text)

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
    async def test_numbering_overhead_is_counted_before_any_sdk_process(self):
        # Original source fits the reader's byte budget, but citation prefixes
        # do not bypass the unchanged encoded provider-request limit.
        files = [{"path": f"source{index}.py", "gitBlob": "a" * 40, "content": "\n" * 32768} for index in range(8)]
        self.assertEqual(sum(len(item["content"].encode()) for item in files), 262144)
        context = {"files": numbered_source_files(files)}
        self.assertGreater(len(json.dumps(context).encode()), 1_048_576)
        with tempfile.TemporaryDirectory() as directory:
            helper = Path(directory) / "fixture.mjs"; helper.write_text("throw new Error('must not execute');")
            provider = CopilotProvider(token="fixture", helper=helper)
            with patch("trail.autofill_provider.asyncio.create_subprocess_exec") as launch:
                with self.assertRaises(AutofillError) as error:
                    await provider.suggest(context)
            self.assertEqual(error.exception.code, "context_too_large")
            launch.assert_not_called()

    async def test_helper_diagnostics_cross_only_fixed_phase_category_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            helper = Path(directory) / "fixture.mjs"
            for phase, category, expected in [("response", "response_invalid_json", ("response", "response_invalid_json")),
                                               ("private-source-secret", "Bearer fixture-secret", ("runtime", "sdk_failure")),
                                               ({"secret": "fixture-secret"}, ["private-source-secret"], ("runtime", "sdk_failure"))]:
                payload = {"ok": False, "code": "suggestion_invalid", "message": "Bearer fixture-secret", "phase": phase, "category": category}
                helper.write_text("process.stdout.write(" + json.dumps(json.dumps(payload)) + ");")
                provider = CopilotProvider(token="fixture", helper=helper)
                with self.assertRaises(AutofillError) as error:
                    await provider.suggest({"files": []})
                self.assertEqual(error.exception.diagnostic, {"stage": "helper", "phase": expected[0], "category": expected[1]})
                self.assertNotIn("fixture-secret", str(error.exception))
                self.assertNotIn("private-source-secret", json.dumps(error.exception.diagnostic))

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
