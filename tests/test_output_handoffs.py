import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from trail.adapters import dispatch
from trail.handoffs import HandoffError, HandoffStore
from trail.jobs import JobStore
from trail.metadata import ValidationError
from trail.registry import Adapter, port
from trail.security import owner_key, private_json
from trail.service import create_app


class OutputHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.owner = owner_key("issuer", "owner")
        self.store = JobStore(self.root)
        self.handoffs = HandoffStore(self.store)
        task = {"id": "fit", "adapter": "test.fit.v1", "inputs": [], "outputs": [{"name": "result", "type": "object"}]}
        request = {"schemaVersion": 1, "pipeline": {"id": "synthetic", "tasks": [task], "connections": []}, "slices": [{"id": "target"}]}
        with patch("trail.workflows.catalog", return_value={task["adapter"]: SimpleNamespace(inputs=[], outputs=task["outputs"])}):
            self.job = self.store.create(self.owner, {"issuer": "issuer", "subject": "owner"}, request)["id"]
        self.directory = self.root / self.job / "slice-00000"
        self.directory.mkdir()
        self.selection = {"schemaVersion": 1, "sliceId": "slice-00000", "taskId": "fit", "outputName": "result"}
        self.artifact = {"id": "source artifact", "path": "/arc/projects/example/model image.fits", "name": "Modèle image.fits", "kind": "image", "mime_type": "application/fits"}
        self.complete()

    def tearDown(self):
        self.temp.cleanup()

    def complete(self, *, artifacts=None, output=None, status="completed"):
        private_json(self.directory / "fit.state.json", {"status": status, "artifacts": artifacts if artifacts is not None else [self.artifact]})
        private_json(self.directory / "fit.outputs.json", {"result": output if output is not None else {"converged": True}})

    def test_owner_bound_opaque_handoff_uses_only_server_completed_descriptor(self):
        public = self.store.get(self.owner, self.job)["slices"][0]["outputOptions"][0]
        self.assertTrue(public["available"])
        self.assertNotIn("path", public)
        self.assertRegex(public["artifactId"], "^[0-9a-f]{64}$")
        handoff = self.handoffs.create(self.owner, self.job, {**self.selection, "artifactId": public["artifactId"]})
        self.assertRegex(handoff["id"], "^[0-9a-f]{64}$")
        descriptor = self.handoffs.resolve(self.owner, handoff["id"])
        self.assertEqual(descriptor["path"], self.artifact["path"])
        self.assertEqual(descriptor["name"], self.artifact["name"])
        self.assertEqual(descriptor, self.handoffs.resolve(self.owner, handoff["id"]))
        with self.assertRaises(HandoffError):
            self.handoffs.resolve(owner_key("issuer", "other"), handoff["id"])
        with self.assertRaises(HandoffError):
            self.handoffs.create(owner_key("issuer", "other"), self.job, self.selection)

    def test_intermediate_completion_survives_later_job_failure_but_pending_is_blocked(self):
        tasks = [
            {"id": "fit", "adapter": "test.fit.v1", "inputs": [], "outputs": [{"name": "result", "type": "object"}]},
            {"id": "later", "adapter": "test.later.v1", "inputs": [{"name": "value", "type": "object"}], "outputs": [{"name": "result", "type": "object"}]},
        ]
        request = {"schemaVersion": 1, "pipeline": {"id": "intermediate", "tasks": tasks, "connections": [{"from": {"task": "fit", "output": "result"}, "to": {"task": "later", "input": "value"}}]}, "slices": [{"id": "target"}]}
        entries = {task["adapter"]: SimpleNamespace(inputs=task["inputs"], outputs=task["outputs"]) for task in tasks}
        with patch("trail.workflows.catalog", return_value=entries):
            job = self.store.create(self.owner, {"issuer": "issuer", "subject": "owner"}, request)["id"]
        directory = self.root / job / "slice-00000"
        private_json(directory / "fit.state.json", {"status": "completed", "artifacts": [self.artifact]})
        private_json(directory / "fit.outputs.json", {"result": {"converged": True}})
        private_json(directory / "later.state.json", {"status": "failed"})
        private_json(directory / "state.json", {"status": "failed"})
        self.store.update(job, "failed")
        options = self.store.get(self.owner, job)["slices"][0]["outputOptions"]
        self.assertEqual([option["taskId"] for option in options if option["available"]], ["fit"])
        self.assertEqual(self.handoffs.create(self.owner, job, self.selection)["kind"], "image")
        with self.assertRaises(HandoffError):
            self.handoffs.create(self.owner, job, {**self.selection, "taskId": "later"})
        private_json(directory / "fit.state.json", {"status": "running"})
        with self.assertRaises(HandoffError):
            self.handoffs.create(self.owner, job, self.selection)

    def test_client_path_or_url_and_unsupported_output_are_rejected(self):
        for field in ("path", "url"):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                self.handoffs.create(self.owner, self.job, {**self.selection, field: "/arc/projects/another/secret"})
        for path in ("/etc/passwd", "/arc/projects/a/../secret", "https://example.invalid/image.fits"):
            self.complete(artifacts=[{**self.artifact, "path": path}])
            with self.subTest(path=path), self.assertRaises(HandoffError):
                self.handoffs.create(self.owner, self.job, self.selection)
        self.complete(artifacts=[], output={"step_id": "opaque", "files": [{"kind": "image", "url": "api/step/image.fits"}]})
        option = self.store.get(self.owner, self.job)["slices"][0]["outputOptions"][0]
        self.assertFalse(option["available"])
        with self.assertRaises(HandoffError):
            self.handoffs.create(self.owner, self.job, self.selection)

    def test_cube_file_and_multiple_fit_artifacts_require_explicit_selection(self):
        self.complete(artifacts=[], output={"files": [self.artifact, {**self.artifact, "path": "/arc/projects/example/second.fits"}]})
        options = self.store.get(self.owner, self.job)["slices"][0]["outputOptions"]
        self.assertEqual(len(options), 2)
        self.assertNotEqual(options[0]["artifactId"], options[1]["artifactId"])
        with self.assertRaises(ValidationError):
            self.handoffs.create(self.owner, self.job, self.selection)
        self.assertEqual(self.handoffs.create(self.owner, self.job, {**self.selection, "artifactId": options[1]["artifactId"]})["kind"], "image")

    def test_expiry_and_changed_manifest_cannot_reuse_old_handoff(self):
        handoff = self.handoffs.create(self.owner, self.job, self.selection)
        self.complete(artifacts=[{**self.artifact, "mime_type": "image/png"}])
        with self.assertRaises(HandoffError) as error:
            self.handoffs.resolve(self.owner, handoff["id"])
        self.assertEqual(error.exception.status, 409)
        with patch("trail.handoffs.time.time", return_value=handoff["expiresAt"] + 1), self.assertRaises(HandoffError):
            self.handoffs.resolve(self.owner, handoff["id"])

    def test_symlinked_completion_record_is_not_followed(self):
        path = self.directory / "fit.outputs.json"
        path.unlink()
        private_json(self.root / "elsewhere.json", {"result": self.artifact})
        path.symlink_to(self.root / "elsewhere.json")
        private_json(self.directory / "fit.state.json", {"status": "completed"})
        with self.assertRaises(HandoffError):
            self.handoffs.create(self.owner, self.job, self.selection)

    def test_api_auth_and_missing_output_do_not_expose_paths(self):
        app = create_app(root=self.root, token="x" * 40, start_workers=False)
        headers = {"Authorization": "Bearer " + "x" * 40, "x-candiapl-issuer": "issuer", "x-candiapl-subject": "owner"}
        with TestClient(app) as client:
            path = f"/api/jobs/{self.job}/handoffs"
            self.assertEqual(client.post(path, json=self.selection).status_code, 401)
            response = client.post(path, json=self.selection, headers=headers)
            self.assertEqual(response.status_code, 201)
            self.assertNotIn("/arc/", response.text)
            handoff_id = response.json()["id"]
            self.assertEqual(client.get("/api/handoffs/silken/" + handoff_id).status_code, 401)
            wrong = {**headers, "x-candiapl-subject": "other"}
            missing = client.get("/api/handoffs/silken/" + handoff_id, headers=wrong)
            self.assertEqual(missing.status_code, 404)
            self.assertNotIn("/arc/", missing.text)

    def test_dispatch_persists_only_validated_completed_outputs(self):
        def example(parameters):
            return {"result": {"value": 3}}
        entry = Adapter("example.v1", example, "Synthetic callable", (), (port("result"),))
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"TRAIL_SLICE_DIR": directory}), patch("trail.registry.catalog", return_value={entry.id: entry}):
            result = dispatch(entry.id, {"taskId": "example"}, {})
            self.assertEqual(json.loads((Path(directory) / "example.outputs.json").read_text()), result)
            self.assertEqual(json.loads((Path(directory) / "example.state.json").read_text())["status"], "completed")


if __name__ == "__main__":
    unittest.main()
