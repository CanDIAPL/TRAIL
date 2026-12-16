"""Trust and lifecycle tests for published headless tool discovery."""
import copy
import io
from contextlib import contextmanager
from types import SimpleNamespace
from trail.security import public_error
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from trail.adapters import dispatch
from trail.cleanup import cancel_remote_step
from trail.integrations import published
from trail.metadata import ValidationError
from trail.registry import approved_callable, public_catalog
from trail.security import private_json
from trail.workflows import validate_job, validate_registered_contracts

FIXTURE = Path(__file__).parent / "fixtures" / "headless-registry-entry.json"


class PublishedToolTests(unittest.TestCase):
    @contextmanager
    def _published_owner_fixture(self, code, message, *, recover=None, timeout=1000, cancel_at=None):
        clock, polls, posts, cleanups = [0], [], [], []
        worker_id = "tool-0123456789ab"

        def call(url, path, **kwargs):
            self.assertEqual(kwargs["owner_headers"]["x-candiapl-subject"], "owner")
            if kwargs.get("method") == "POST":
                self.assertEqual(path, "/api/trail/service/steps")
                posts.append(kwargs["body"])
                return {"id": worker_id}
            self.assertEqual(path, "/api/trail/service/steps/" + worker_id)
            polls.append(clock[0])
            if recover is not None and len(polls) > recover:
                return {"status": "completed", "outputs": self.outputs}
            raw = io.BytesIO(json.dumps({"error": "pipeline_unavailable", "message": message}).encode("utf-8"))
            raise urllib.error.HTTPError(url + path, code, "fixture", None, raw)

        def sleep(delta):
            clock[0] += delta
            if cancel_at is not None and clock[0] >= cancel_at:
                (self.directory / "cancel").touch()

        def cleanup(path, identity, *, status):
            self.assertEqual(identity, self.parameters["identity"])
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["id"], worker_id)
            cleanups.append(status)
            return False

        with patch.dict(os.environ, {"TRAIL_STEP_TIMEOUT_SECONDS": str(timeout)}), patch.object(published, "upstream_json", call), patch.object(published, "time", SimpleNamespace(time=lambda:clock[0], monotonic=lambda:clock[0], sleep=sleep)), patch("trail.cleanup.cancel_remote_step", side_effect=cleanup):
            yield {"invoke": lambda:published._run_tool(self.record, self.parameters, self.inputs),
                   "polls": polls, "posts": posts, "cleanups": cleanups, "clock": clock}

    def test_owner_readiness_keeps_existing_published_worker(self):
        with self._published_owner_fixture(503, "The owner's CANFAR workspace is still starting.", recover=9) as run:
            self.assertEqual(run["invoke"](), self.outputs)
            self.assertEqual(run["invoke"](), self.outputs)
            self.assertEqual(run["polls"], list(range(0, 271, 30)))
            self.assertEqual(len(run["posts"]), 1)
            self.assertEqual(run["cleanups"], [])

    def test_owner_sign_in_recovers_just_before_deadline(self):
        with self._published_owner_fixture(409, "The job owner needs an active SILKEN sign-in to continue this pipeline", recover=2, timeout=61) as run:
            self.assertEqual(run["invoke"](), self.outputs)
            self.assertEqual(run["polls"], [0, 30, 60])
            self.assertEqual(len(run["posts"]), 1)
            self.assertEqual(run["cleanups"], [])

    def test_owner_wait_timeout_diagnostic_and_exact_cleanup(self):
        with self._published_owner_fixture(503, "The owner's CANFAR workspace is still starting.", timeout=61) as run:
            with self.assertRaises(ValidationError) as caught:
                run["invoke"]()
            self.assertRegex(public_error(caught.exception), "Open SILKEN, sign in if needed")
            self.assertEqual(run["polls"], [0, 30, 60])
            self.assertEqual(run["clock"], [61])
            self.assertEqual(len(run["posts"]), 1)
            self.assertEqual(run["cleanups"], ["failed"])

    def test_generic_conflict_and_service_unavailable_retry_unchanged(self):
        for code in (409, 503):
            with self.subTest(code=code):
                with self._published_owner_fixture(code, "Other worker failure") as run:
                    with self.assertRaises(urllib.error.HTTPError):
                        run["invoke"]()
                    self.assertEqual(run["polls"], [0, 2, 6, 14, 30, 60, 90])
                    self.assertEqual(len(run["posts"]), 1)
                    self.assertEqual(run["cleanups"], ["failed"])
                (self.directory / "analysis.state.json").unlink()

    def test_cancellation_during_owner_wait_cleans_once(self):
        with self._published_owner_fixture(503, "The owner's CANFAR workspace is still starting.", cancel_at=30) as run:
            with self.assertRaises(published.StepCancelled):
                run["invoke"]()
            self.assertEqual(run["polls"], [0])
            self.assertEqual(len(run["posts"]), 1)
            self.assertEqual(run["cleanups"], ["cancelled"])


    def setUp(self):
        self.raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.record = published._registry_entry(self.raw)
        self.entry = published._adapter(self.record)
        published._CACHE.update(url=None, time=0.0, entries=None, error=None)
        self.environment = patch.dict(os.environ, {
            "TRAIL_INTEGRATIONS": "published",
            "TRAIL_PUBLISHED_REGISTRY_URL": "https://portal.example/api/pipeline-builder/registry",
            "TRAIL_CALLBACK_URL": "https://worker.example",
            "TRAIL_CALLBACK_TOKEN": "test-credential-" * 3,
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name) / "slice-00000"
        self.directory.mkdir()
        self.slice_environment = patch.dict(os.environ, {"TRAIL_SLICE_DIR": str(self.directory)})
        self.slice_environment.start()
        self.addCleanup(self.slice_environment.stop)
        self.parameters = {"taskId": "analysis", "jobId": "job", "sliceId": "slice-00000",
                           "identity": {"issuer": "trusted-issuer", "subject": "owner"}}
        self.inputs = {"science": "/arc/home/owner/input.fits", "bands": ["r", "g"],
                       "iterations": 25, "mask": None, "verbose": False}
        self.outputs = {"model": "/arc/home/owner/run/model.fits", "summary": {"chiSquared": 1.25}, "artifacts": []}

    def test_fixture_is_projected_without_a_second_port_definition(self):
        approved_callable(self.entry.callable, [p["name"] for p in self.record["inputs"]])
        self.assertEqual(list(self.entry.inputs), self.record["inputs"])
        self.assertEqual(list(self.entry.outputs), self.record["outputs"])
        with patch("trail.registry.catalog", return_value={self.entry.id: self.entry}):
            item = public_catalog()[0]
        self.assertEqual(item["label"], self.raw["label"])
        self.assertEqual(item["publicationId"], self.raw["publicationId"])
        self.assertEqual(item["revisionId"], self.raw["revisionId"])
        self.assertEqual(item["contractHash"], self.raw["contractHash"])
        self.assertNotIn("execution", item)
        self.assertNotIn("command", item)

    def test_invalid_or_unbound_publication_records_are_rejected(self):
        cases = []
        for key, value in (("id", "os.system"), ("revisionId", "latest"), ("contractHash", "x" * 64)):
            item = copy.deepcopy(self.raw)
            item[key] = value
            cases.append(item)
        item = copy.deepcopy(self.raw)
        item["execution"]["image"] = "registry.example/team/tool:latest"
        cases.append(item)
        item = copy.deepcopy(self.raw)
        item["inputs"][0]["cardinality"] = "unknown"
        cases.append(item)
        item = copy.deepcopy(self.raw)
        item["inputs"][0]["name"] = "parameters"
        cases.append(item)
        for item in cases:
            with self.subTest(item=item["id"]), self.assertRaises(ValidationError):
                published._registry_entry(item)

    def test_catalogue_origin_is_fixed_and_must_use_https(self):
        for value in ("http://registry.example/tools", "https://user:password@registry.example/tools",
                      "https://registry.example/tools?token=x", "https://registry.example/../tools"):
            with self.subTest(value=value), patch.dict(os.environ, {"TRAIL_PUBLISHED_REGISTRY_URL": value}), self.assertRaises(ValidationError):
                published._registry_url()
        with patch.dict(os.environ, {"TRAIL_PUBLISHED_REGISTRY_URL": "http://127.0.0.1:1234/registry"}):
            self.assertEqual(published._registry_url(), "http://127.0.0.1:1234/registry")

    def test_submission_refresh_observes_withdrawal_despite_display_cache(self):
        with patch.object(published, "_fetch_registry", side_effect=[{self.entry.id: self.record}, {}]) as fetch:
            self.assertIn(self.entry.id, published.registry_entries())
            self.assertIn(self.entry.id, published.registry_entries())
            published.refresh_registry()
            self.assertEqual(published.registry_entries(), {})
            self.assertEqual(fetch.call_count, 2)

    def test_outage_drops_cached_runnable_entries_but_preserves_cleanup(self):
        with patch.object(published, "_fetch_registry", side_effect=[{self.entry.id: self.record}, OSError("network down")]):
            self.assertIn(self.entry.id, published.registry_entries())
            published.refresh_registry()
            integration = published.register()
            self.assertEqual([a.id for a in integration.adapters], [published.CLEANUP_ADAPTER])
            self.assertTrue(integration.adapters[0].hidden)
            self.assertFalse(published.ready())

    def test_dispatch_sends_only_revision_reference_inputs_and_owner(self):
        with patch("trail.registry.catalog", return_value={self.entry.id: self.entry}) as catalogue, patch.object(
            published, "upstream_json", side_effect=[
                {"id": "tool-0123456789ab"},
                {"status": "completed", "outputs": self.outputs, "artifacts": []},
            ]
        ) as callback:
            self.assertEqual(dispatch(self.entry.id, self.parameters, self.inputs), self.outputs)
        catalogue.assert_called_once_with(refresh_published=True)
        first = callback.call_args_list[0]
        body = first.kwargs["body"]
        self.assertEqual(set(body), {"adapter", "tool", "inputs", "idempotencyKey"})
        self.assertEqual(body["adapter"], published.CLEANUP_ADAPTER)
        self.assertEqual(body["tool"], {"id": self.raw["publicationId"], "revisionId": self.raw["revisionId"],
                                        "contractHash": self.raw["contractHash"]})
        self.assertEqual(body["inputs"], self.inputs)
        self.assertEqual(first.kwargs["owner_headers"], {"x-candiapl-issuer": "trusted-issuer", "x-candiapl-subject": "owner"})
        self.assertNotIn("image", json.dumps(body))
        state = json.loads((self.directory / "analysis.state.json").read_text())
        self.assertEqual(state["cleanupAdapter"], published.CLEANUP_ADAPTER)
        self.assertEqual(state["status"], "completed")
        self.assertNotIn("submission", state)

    def test_completed_outputs_are_bound_to_the_original_request(self):
        with patch.object(published, "upstream_json", side_effect=[
            {"id": "tool-0123456789ab"}, {"status": "completed", "outputs": self.outputs},
        ]) as callback:
            self.assertEqual(published._run_tool(self.record, self.parameters, self.inputs), self.outputs)
            self.assertEqual(published._run_tool(self.record, self.parameters, self.inputs), self.outputs)
            self.assertEqual(callback.call_count, 2)
            with self.assertRaisesRegex(ValidationError, "different approved request"):
                published._run_tool(self.record, self.parameters, {**self.inputs, "iterations": 2})

    def test_malformed_submission_responses_retain_retryable_cleanup(self):
        state_path = self.directory / "analysis.state.json"
        for response in (None, [], {}, {"id": "not-an-owned-tool"}):
            with self.subTest(response=response):
                state_path.unlink(missing_ok=True)
                with patch("trail.registry.catalog", return_value={self.entry.id: self.entry}), patch.object(
                    published, "upstream_json", return_value=response
                ) as callback:
                    with self.assertRaisesRegex(ValidationError, "invalid worker ID"):
                        dispatch(self.entry.id, self.parameters, self.inputs)
                self.assertEqual(callback.call_count, 1)
                state = json.loads(state_path.read_text())
                self.assertEqual(state["remoteCleanup"], "unconfirmed")
                self.assertEqual(state["status"], "failed")
                self.assertEqual(state["submission"]["idempotencyKey"], state["idempotencyKey"])
                self.assertEqual(state["submission"]["inputs"], self.inputs)

    def test_post_response_validation_is_not_a_definitive_rejection(self):
        state_path = self.directory / "analysis.state.json"
        for message in ("Upstream redirects are forbidden", "Upstream JSON response is too large"):
            with self.subTest(message=message):
                state_path.unlink(missing_ok=True)
                with patch.object(published, "upstream_json", side_effect=ValidationError(message)):
                    with self.assertRaises(ValidationError):
                        published._run_tool(self.record, self.parameters, self.inputs)
                state = json.loads(state_path.read_text())
                self.assertEqual(state["remoteCleanup"], "unconfirmed")
                self.assertIn("submission", state)
                with patch.object(published, "upstream_json", return_value={"found": False}):
                    self.assertEqual(published.cancel_step(state=state, identity=self.parameters["identity"]), "pending")

    def test_later_refusal_cannot_erase_an_earlier_uncertain_submission(self):
        refusal = urllib.error.HTTPError("https://worker.example", 401, "refused", {},
                                         io.BytesIO(b'{"error":"session_expired"}'))
        with patch.object(published, "upstream_json", side_effect=[
            urllib.error.URLError("response lost"), refusal,
        ]) as callback, patch.object(published.time, "sleep"):
            with self.assertRaises(ValidationError):
                published._run_tool(self.record, self.parameters, self.inputs)
        state = json.loads((self.directory / "analysis.state.json").read_text())
        self.assertEqual(state["remoteCleanup"], "unconfirmed")
        self.assertEqual(callback.call_count, 2)
        self.assertEqual(callback.call_args_list[0].kwargs["body"], callback.call_args_list[1].kwargs["body"])
        self.assertIn("submission", state)

    def test_an_uncertain_key_cannot_be_reused_with_changed_inputs(self):
        with patch.object(published, "upstream_json", side_effect=urllib.error.URLError("response lost")), patch.object(published.time, "sleep"):
            with self.assertRaises(urllib.error.URLError):
                published._run_tool(self.record, self.parameters, self.inputs)
        state_path = self.directory / "analysis.state.json"
        before = state_path.read_bytes()
        with patch.object(published, "upstream_json") as callback:
            with self.assertRaisesRegex(ValidationError, "does not match"):
                published._run_tool(self.record, self.parameters, {**self.inputs, "iterations": 2})
        callback.assert_not_called()
        self.assertEqual(state_path.read_bytes(), before)

    def test_a_resumed_uncertain_submission_keeps_its_cleanup_record(self):
        with patch.object(published, "upstream_json", return_value={}):
            with self.assertRaises(ValidationError):
                published._run_tool(self.record, self.parameters, self.inputs)
        path = self.directory / "analysis.state.json"
        before = json.loads(path.read_text())
        refusal = urllib.error.HTTPError("https://worker.example", 401, "refused", {},
                                         io.BytesIO(b'{"error":"session_expired"}'))
        with patch.object(published, "upstream_json", side_effect=refusal):
            with self.assertRaises(ValidationError):
                published._run_tool(self.record, self.parameters, self.inputs)
        after = json.loads(path.read_text())
        self.assertEqual(after["remoteCleanup"], "unconfirmed")
        self.assertEqual(after["submission"], before["submission"])
        self.assertEqual(after["idempotencyKey"], before["idempotencyKey"])

    def test_transport_retry_retains_exact_idempotency_and_unconfirmed_cleanup(self):
        with patch.object(published, "upstream_json", side_effect=urllib.error.URLError("network")), patch.object(published.time, "sleep"):
            with self.assertRaises(urllib.error.URLError):
                published._run_tool(self.record, self.parameters, self.inputs)
        state = json.loads((self.directory / "analysis.state.json").read_text())
        self.assertEqual(state["remoteCleanup"], "unconfirmed")
        self.assertEqual(state["submission"]["idempotencyKey"], state["idempotencyKey"])
        self.assertEqual(state["submission"]["inputs"], self.inputs)
        self.assertNotIn("id", state)

    def test_definitive_credential_error_uses_fixed_product_message(self):
        error = urllib.error.HTTPError("https://worker.example/private", 409, "private data", {},
                                       io.BytesIO(b'{"code":"registry_credentials_required","password":"never echo"}'))
        with patch.object(published, "upstream_json", side_effect=error):
            with self.assertRaisesRegex(ValidationError, "Connect your account") as failure:
                published._run_tool(self.record, self.parameters, self.inputs)
        self.assertNotIn("never echo", str(failure.exception))
        self.assertNotIn("worker.example", str(failure.exception))
        state = json.loads((self.directory / "analysis.state.json").read_text())
        self.assertNotIn("submission", state)
        self.assertNotIn("remoteCleanup", state)

    def test_unknown_output_keys_or_bad_declared_types_fail(self):
        bad = [dict(self.outputs, injected="extra"), {**self.outputs, "summary": "not an object"}]
        for index, outputs in enumerate(bad):
            parameters = {**self.parameters, "taskId": "bad" + str(index)}
            with self.subTest(index=index), patch.object(published, "upstream_json", side_effect=[
                {"id": "tool-0123456789ab"}, {"status": "completed", "outputs": outputs},
            ]), self.assertRaises(ValidationError):
                published._run_tool(self.record, parameters, self.inputs)

    def test_cancellation_still_works_after_publication_is_withdrawn(self):
        cleanup = published.Adapter(published.CLEANUP_ADAPTER, published._disabled, "cleanup",
                                    (published.port("value"),), (published.port("result"),), cancel=published.cancel_step, hidden=True)
        path = self.directory / "analysis.state.json"
        private_json(path, {"id": "tool-0123456789ab", "adapter": self.entry.id,
                            "cleanupAdapter": published.CLEANUP_ADAPTER, "status": "running"})
        with patch("trail.cleanup.catalog", return_value={published.CLEANUP_ADAPTER: cleanup}), patch.object(
            published, "upstream_json", return_value={"status": "cancelled"}
        ) as callback:
            self.assertTrue(cancel_remote_step(path, self.parameters["identity"], status="cancelled"))
        self.assertEqual(callback.call_args.kwargs["method"], "DELETE")
        self.assertEqual(json.loads(path.read_text())["remoteCleanup"], "confirmed")

    def test_ambiguous_create_lookup_does_not_claim_missing_job_is_cleaned(self):
        cleanup = published.Adapter(published.CLEANUP_ADAPTER, published._disabled, "cleanup",
                                    (published.port("value"),), (published.port("result"),), cancel=published.cancel_step, hidden=True)
        path = self.directory / "analysis.state.json"
        body = {"adapter": published.CLEANUP_ADAPTER, "tool": {"id": self.raw["publicationId"]},
                "inputs": self.inputs, "idempotencyKey": "x" * 64}
        pending = {"adapter": self.entry.id, "cleanupAdapter": published.CLEANUP_ADAPTER,
                   "idempotencyKey": body["idempotencyKey"], "submission": body, "status": "failed"}
        private_json(path, pending)
        with patch("trail.cleanup.catalog", return_value={published.CLEANUP_ADAPTER: cleanup}), patch.object(
            published, "upstream_json", return_value={"found": False}
        ) as callback:
            self.assertFalse(cancel_remote_step(path, self.parameters["identity"]))
            self.assertEqual(callback.call_count, 1)
            self.assertEqual(json.loads(path.read_text())["remoteCleanup"], "requested")
        with patch("trail.cleanup.catalog", return_value={published.CLEANUP_ADAPTER: cleanup}), patch.object(
            published, "upstream_json", side_effect=[{"found": True, "step": {"id": "tool-0123456789ab"}}, {"status": "cancelled"}]
        ) as callback:
            self.assertTrue(cancel_remote_step(path, self.parameters["identity"]))
            self.assertEqual(callback.call_count, 2)
            self.assertEqual(json.loads(path.read_text())["id"], "tool-0123456789ab")

    def test_explicit_scalar_unions_preserve_values_without_coercion(self):
        from trail.metadata import variable
        from trail.workflows import validate_value
        port = variable({"name": "references", "type": "array", "nestedSchema": {
            "type": "array", "items": {"type": "object", "properties": {
                "extension": {"type": ["integer", "string"]}}, "required": ["extension"]},
        }}, "port")
        values = [{"extension": 0}, {"extension": "SCI"}, {"extension": "1"}]
        before = copy.deepcopy(values)
        validate_value(values, port)
        self.assertEqual(values, before)
        self.assertIs(type(values[0]["extension"]), int)
        self.assertIs(type(values[2]["extension"]), str)
        for value in (False, None, 1.5, {}, []):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                validate_value([{"extension": value}], port)

    def test_approved_defaults_are_not_overridable_by_graph_metadata(self):
        task = {"id": "analysis", "adapter": self.entry.id, "description": "",
                "inputs": copy.deepcopy(list(self.entry.inputs)), "outputs": copy.deepcopy(list(self.entry.outputs))}
        validate_registered_contracts({"tasks": [task]}, {self.entry.id: self.entry})
        task["inputs"][2]["defaultValue"] = 999
        with self.assertRaisesRegex(ValidationError, "defaultValue"):
            validate_registered_contracts({"tasks": [task]}, {self.entry.id: self.entry})

    def test_declared_default_is_materialized_as_a_real_external_dataset(self):
        task = {"id": "analysis", "adapter": self.entry.id, "description": "",
                "inputs": copy.deepcopy(list(self.entry.inputs)), "outputs": copy.deepcopy(list(self.entry.outputs))}
        task["inputs"][2]["required"] = True
        task["inputs"][2]["cardinality"] = "one"
        entry = published._adapter({**self.record, "inputs": task["inputs"]})
        graph = {"id": "analysisGraph", "tasks": [task], "connections": [],
                 "externalInputs": [{"task": task["id"], "input": p["name"]} for p in task["inputs"]]}
        supplied = {"science": self.inputs["science"], "bands": self.inputs["bands"]}
        with patch("trail.workflows.catalog", return_value={entry.id: entry}) as catalogue:
            job = validate_job({"schemaVersion": 1, "name": "Default check", "pipeline": graph,
                                "slices": [{"id": "one", "inputs": {"analysis": supplied}}]})
        catalogue.assert_called_once_with(refresh_published=True)
        self.assertEqual(job["slices"][0]["inputs"]["analysis"]["iterations"], 25)
        self.assertIs(job["slices"][0]["inputs"]["analysis"]["verbose"], False)
        self.assertEqual(supplied, {"science": self.inputs["science"], "bands": self.inputs["bands"]})


if __name__ == "__main__":
    unittest.main()
