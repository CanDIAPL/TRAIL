"""Owner-scoped GitHub access must precede every source/cache/task handoff."""

import asyncio
import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
import urllib.error
from unittest.mock import patch

from fastapi.testclient import TestClient

from trail.autofill import AutofillService
from trail.autofill_sources import AutofillError, GitHubSourceAccess, GitHubSourceReader, SourceRevision, github_source_access
from trail.metadata import ValidationError
from trail.security import NoRedirect
from trail.service import create_app
from test_autofill import ProviderFixture, REQUEST


TOKEN_A = "fixture-user-a-private-token"
TOKEN_B = "fixture-user-b-private-token"


class GitHubFixture:
    def __init__(self):
        self.repositories = {"owner/repo": {"id": 7, "private": True}, "owner/second": {"id": 8, "private": True}}
        self.grants = {TOKEN_A: {"owner/repo"}, TOKEN_B: {"owner/repo", "owner/second"}}
        self.deny_contents = set()
        self.calls = []
        self.content = b"def example(value): return value\n"
        self.blob = hashlib.sha1(b"blob " + str(len(self.content)).encode() + b"\0" + self.content).hexdigest()

    def fetch(self, path, token):
        self.calls.append((path, token))
        parts = path.split("/")
        repository = "/".join(parts[2:4])
        data = self.repositories.get(repository)
        if data is None or (token and repository not in self.grants.get(token, set())) or (not token and data["private"]):
            raise urllib.error.HTTPError(path, 404, "fixture-private-detail " + token, {}, None)
        if len(parts) == 4:
            return {"full_name": repository, **data}
        if token in self.deny_contents:
            raise urllib.error.HTTPError(path, 403, "fixture-private-detail " + token, {}, None)
        if parts[5] == "commits":
            return {"sha": "a" * 40, "tree": {"sha": "c" * 40}}
        if parts[5] == "trees":
            return {"sha": "c" * 40, "truncated": False, "tree": [{"path": "main.py", "type": "blob", "mode": "100644", "size": len(self.content), "sha": self.blob}]}
        if parts[5] == "blobs":
            return {"sha": self.blob, "encoding": "base64", "content": base64.b64encode(self.content).decode()}
        raise AssertionError("Unexpected source request")

    def count(self, component):
        return sum(component in path for path, _ in self.calls)


class RequestCredentialTests(unittest.TestCase):
    def test_headers_are_optional_together_and_strictly_bounded(self):
        self.assertIsNone(github_source_access(None, None))
        access = github_source_access(TOKEN_A, "7")
        self.assertEqual(access.repository_id, 7)
        self.assertNotIn(TOKEN_A, repr(access))
        for token, repository_id in [(None, "7"), (TOKEN_A, None), ("", "7"), ("a" * 8193, "7"),
                                     ("has space", "7"), ("has\r\nnewline", "7"), ("nonascii-é", "7"),
                                     (TOKEN_A, "0"), (TOKEN_A, "07"), (TOKEN_A, "+7"), (TOKEN_A, "7.0"),
                                     (TOKEN_A, "9007199254740992")]:
            with self.subTest(repository_id=repository_id), self.assertRaises(AutofillError) as error:
                github_source_access(token, repository_id)
            self.assertEqual(error.exception.status, 400)
            self.assertNotIn(TOKEN_A, str(error.exception))

    def test_global_repository_environment_never_grants_user_private_access(self):
        github = GitHubFixture()
        with patch.dict(os.environ, {"TRAIL_AUTOFILL_REPOSITORY_TOKEN": TOKEN_A, "TRAIL_AUTOFILL_PRIVATE_REPOSITORIES": "owner/repo"}):
            with self.assertRaises(AutofillError) as error:
                GitHubSourceReader(fetch=github.fetch).read(SourceRevision("owner/repo", "a" * 40))
        self.assertEqual(error.exception.status, 403)
        self.assertTrue(all(not token for _, token in github.calls))

    def test_metadata_identity_and_contents_permission_are_both_required(self):
        for mutate in (lambda fixture: fixture.repositories["owner/repo"].update(id=9),
                       lambda fixture: fixture.repositories["owner/repo"].update(full_name="owner/another"),
                       lambda fixture: fixture.deny_contents.add(TOKEN_A)):
            github = GitHubFixture(); mutate(github)
            reader = GitHubSourceReader(access=GitHubSourceAccess(7, TOKEN_A), fetch=github.fetch)
            with self.subTest(mutate=mutate), self.assertRaises(AutofillError) as error:
                reader.read(SourceRevision("owner/repo", "a" * 40))
            self.assertEqual(error.exception.status, 403)
            self.assertEqual(github.count("/git/blobs/"), 0)
            self.assertNotIn(TOKEN_A, str(error.exception))

    def test_authorization_cannot_be_reused_by_another_reader_or_revision(self):
        github = GitHubFixture()
        reader = GitHubSourceReader(access=GitHubSourceAccess(7, TOKEN_A), fetch=github.fetch)
        revision = SourceRevision("owner/repo", "a" * 40)
        authorization = reader.authorize(revision)
        other = reader.for_access(GitHubSourceAccess(7, TOKEN_B))
        for selected, value in ((other, revision), (reader, SourceRevision("owner/repo", "b" * 40))):
            with self.assertRaises(AutofillError):
                selected.read(value, authorization)
        self.assertEqual(github.count("/git/blobs/"), 0)

    def test_credentials_stay_in_headers_at_the_fixed_origin_and_redirects_fail(self):
        class Response:
            def __enter__(self):
                self.content = b"{}"
                return self
            def __exit__(self, *args):
                pass
            def read1(self, maximum):
                content, self.content = self.content, b""
                return content

        with patch("trail.autofill_sources.urllib.request.build_opener") as opener:
            opener.return_value.open.return_value = Response()
            GitHubSourceReader()._json("/repos/owner/repo", TOKEN_A, time.monotonic() + 45)
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.github.com/repos/owner/repo")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + TOKEN_A)
        handler = opener.call_args.args[0]
        self.assertIsInstance(handler, NoRedirect)
        with self.assertRaises(ValidationError):
            handler.redirect_request(request, None, 302, "redirect", {}, "https://untrusted.invalid/source")


class PrivateCacheTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.github = GitHubFixture()
        self.provider = ProviderFixture()
        self.contexts = []
        original = self.provider.suggest

        async def capture(context):
            self.contexts.append(context)
            return await original(context)

        self.provider.suggest = capture
        self.service = AutofillService(Path(self.temporary.name), self.provider, source_reader=GitHubSourceReader(fetch=self.github.fetch))
        self.access = GitHubSourceAccess(7, TOKEN_A)

    async def asyncTearDown(self):
        self.provider.release.set()
        await self.service.close()
        self.temporary.cleanup()

    async def analyze(self, *, owner="owner", access=None, repository="owner/repo"):
        return await self.service.analyze(owner, {**REQUEST, "repository": repository}, repository, source_access=access)

    async def test_private_cache_rechecks_access_and_credentials_never_persist(self):
        first = await self.analyze(access=self.access)
        second = await self.analyze(access=self.access)
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual((self.provider.calls, self.github.count("/git/blobs/")), (1, 1))
        self.assertEqual(self.github.count("/git/commits/"), 3)  # first, final recheck, cache hit
        with self.service.cache.connect() as db:
            payloads = db.execute("SELECT payload FROM suggestions").fetchall()
        for value in (first, second, self.contexts, payloads):
            serialized = json.dumps(value)
            self.assertNotIn(TOKEN_A, serialized)
            self.assertNotIn(TOKEN_B, serialized)
        self.github.grants.pop(TOKEN_A)
        with self.assertRaises(AutofillError) as error:
            await self.analyze(access=self.access)
        self.assertEqual(error.exception.status, 403)
        self.assertNotIn(TOKEN_A, str(error.exception))
        self.assertEqual(self.provider.calls, 1)
        restored = await self.analyze(access=GitHubSourceAccess(7, TOKEN_B))
        self.assertTrue(restored["cached"])
        self.assertEqual(self.provider.calls, 1)

    async def test_cached_metadata_permission_without_contents_is_rejected(self):
        await self.analyze(access=self.access)
        self.github.deny_contents.add(TOKEN_A)
        with self.assertRaises(AutofillError) as error:
            await self.analyze(access=self.access)
        self.assertEqual(error.exception.status, 403)
        self.assertEqual(self.provider.calls, 1)

    async def test_owner_and_canonical_repository_id_isolate_saved_results(self):
        await self.analyze(access=self.access)
        self.assertFalse((await self.analyze(owner="another-owner", access=self.access))["cached"])
        self.github.repositories["owner/repo"]["id"] = 9
        with self.assertRaises(AutofillError):
            await self.analyze(access=self.access)
        self.assertFalse((await self.analyze(access=GitHubSourceAccess(9, TOKEN_A)))["cached"])
        self.assertEqual(self.provider.calls, 3)

    async def test_public_cache_stays_anonymous_and_cannot_outlive_private_visibility(self):
        self.github.repositories["owner/repo"]["private"] = False
        await self.analyze()
        self.assertTrue((await self.analyze())["cached"])
        self.assertEqual((self.provider.calls, self.github.count("/git/blobs/")), (1, 1))
        self.assertTrue(all(not token for _, token in self.github.calls))
        self.github.repositories["owner/repo"]["private"] = True
        with self.assertRaises(AutofillError):
            await self.analyze()
        self.assertEqual(self.provider.calls, 1)

    async def test_unauthorized_consumer_cannot_join_an_existing_private_operation(self):
        self.provider.release.clear()
        pending = asyncio.create_task(self.analyze(access=self.access))
        await self.provider.started.wait()
        with self.assertRaises(AutofillError):
            await self.analyze()
        self.provider.release.set()
        self.assertFalse((await pending)["cached"])
        self.assertEqual(self.provider.calls, 1)

    async def test_access_revoked_during_inference_cannot_receive_its_result(self):
        self.provider.release.clear()
        pending = asyncio.create_task(self.analyze(access=self.access))
        await self.provider.started.wait()
        self.github.grants.pop(TOKEN_A)
        self.provider.release.set()
        with self.assertRaises(AutofillError) as error:
            await pending
        self.assertEqual(error.exception.status, 403)
        self.assertEqual(self.provider.calls, 1)

    async def test_shared_consumer_is_rechecked_with_its_own_credential(self):
        self.provider.release.clear()
        first = asyncio.create_task(self.analyze(access=self.access))
        await self.provider.started.wait()
        second_authorized = asyncio.Event()
        authorize = self.service._authorize

        async def observe_authorization(reader, revision):
            result = await authorize(reader, revision)
            if reader._access and reader._access.token == TOKEN_B:
                second_authorized.set()
            return result

        self.service._authorize = observe_authorization
        second = asyncio.create_task(self.analyze(access=GitHubSourceAccess(7, TOKEN_B)))
        # The event is set after the threaded check returns to the event loop;
        # the second consumer then joins the still-blocked shared model task.
        await asyncio.wait_for(second_authorized.wait(), timeout=2)
        self.github.grants.pop(TOKEN_B)
        self.provider.release.set()
        self.assertFalse((await first)["cached"])
        with self.assertRaises(AutofillError) as error:
            await second
        self.assertEqual(error.exception.status, 403)
        self.assertEqual(self.provider.calls, 1)

    async def test_parallel_users_and_repositories_never_share_source_tokens(self):
        first, second = await asyncio.gather(self.analyze(access=self.access),
                                           self.analyze(owner="another-owner", repository="owner/second", access=GitHubSourceAccess(8, TOKEN_B)))
        self.assertEqual(self.provider.calls, 2)
        self.assertEqual(first["source"]["repositoryId"], 7)
        self.assertEqual(second["source"]["repositoryId"], 8)
        for path, token in self.github.calls:
            self.assertEqual(token, TOKEN_B if "/owner/second" in path else TOKEN_A)

    async def test_cancelled_authorization_keeps_its_bounded_read_slot(self):
        entered, release = threading.Event(), threading.Event()
        original = self.github.fetch

        def blocked(path, token):
            entered.set()
            if not release.wait(timeout=5):
                raise AssertionError("Fixture authorization did not release")
            return original(path, token)

        self.service.source_reader = GitHubSourceReader(fetch=blocked)
        self.service._max_pending = 1
        pending = asyncio.create_task(self.analyze(access=self.access))
        self.assertTrue(await asyncio.to_thread(entered.wait, 2))
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        try:
            with self.assertRaises(AutofillError) as error:
                await self.analyze(access=self.access)
            self.assertEqual(error.exception.status, 429)
            self.assertEqual(self.provider.calls, 0)
        finally:
            release.set()


class GitHubGatewayTests(unittest.TestCase):
    def test_service_identity_is_checked_before_credentials_or_source_and_body_cannot_override(self):
        github, provider = GitHubFixture(), ProviderFixture()
        with tempfile.TemporaryDirectory() as directory:
            service = AutofillService(Path(directory), provider, source_reader=GitHubSourceReader(fetch=github.fetch))
            app = create_app(root=Path(directory), token="a" * 40, start_workers=False, autofill=service)
            headers = {"Authorization": "Bearer " + "a" * 40, "x-candiapl-issuer": "issuer", "x-candiapl-subject": "owner", "x-candiapl-repository": "owner/repo"}
            access = {"x-candiapl-github-token": TOKEN_A, "x-candiapl-github-repository-id": "7"}
            with TestClient(app) as client:
                unauthenticated = client.post("/api/autofill", headers={"x-candiapl-github-token": TOKEN_A}, json=REQUEST)
                self.assertEqual(unauthenticated.status_code, 401)
                self.assertEqual(github.calls, [])
                missing_id = client.post("/api/autofill", headers={**headers, "x-candiapl-github-token": TOKEN_A}, json=REQUEST)
                self.assertEqual(missing_id.status_code, 400)
                self.assertEqual(github.calls, [])
                overridden = client.post("/api/autofill", headers={**headers, **access}, json={**REQUEST, "token": TOKEN_B})
                self.assertEqual(overridden.status_code, 400)
                self.assertEqual(github.calls, [])
                first = client.post("/api/autofill", headers={**headers, **access}, json=REQUEST)
                self.assertEqual(first.status_code, 200)
                self.assertFalse(first.json()["cached"])
                self.assertNotIn(TOKEN_A, first.text)
                self.assertNotIn("def example", first.text)
                github.grants.pop(TOKEN_A)
                revoked = client.post("/api/autofill", headers={**headers, **access}, json=REQUEST)
                self.assertEqual(revoked.status_code, 403)
                self.assertEqual(revoked.json()["code"], "repository_not_authorized")
                self.assertNotIn(TOKEN_A, revoked.text)
                self.assertNotIn("fixture-private-detail", revoked.text)
                self.assertEqual(provider.calls, 1)


if __name__ == "__main__":
    unittest.main()
