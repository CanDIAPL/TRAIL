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

    def _reviewed_fit(self):
        reference = {
            "id": "5334d965-7286-465b-ad58-161bc0a598c1",
            "revisionId": "fc4eee91-4dfc-45b1-bd5c-cdb446e6af69",
            "contractHash": "320d47d39bb2eaa5f5ddadd3fc27e32187d54fce67d65bba26c93da1e4fb4938",
        }
        adapter = "mmp." + reference["id"] + "." + reference["revisionId"]
        task = {"id": "AstroPhot", "adapter": adapter, "inputs": [], "outputs": [{"name": "results", "type": "object"}]}
        request = {"schemaVersion": 1, "pipeline": {"id": "fit", "tasks": [task], "connections": []}, "slices": [{"id": "target-1"}]}
        with patch("trail.workflows.catalog", return_value={adapter: SimpleNamespace(inputs=[], outputs=task["outputs"])}):
            job = self.store.create(self.owner, {"issuer": "issuer", "subject": "owner"}, request)["id"]
        directory = self.root / job / "slice-00000"
        directory.mkdir()
        stage = {"status": "completed", "adapter": adapter, "id": "tool-0123456789ab",
                 "tool": reference, "requestHash": "a" * 64}
        private_json(directory / "AstroPhot.state.json", stage)
        private_json(directory / "state.json", {"status": "completed"})
        self.store.update(job, "completed")
        return job, directory, stage

    def _write_fit_report(self, directory, stage, report, request_hash=None):
        private_json(directory / "AstroPhot.published.completed.json", {
            "requestHash": request_hash if request_hash is not None else stage["requestHash"], "outputs": {"results": report},
        })
        private_json(directory / "AstroPhot.outputs.json", {"results": report})

    def test_owner_job_read_exposes_original_optimizer_report_and_bounded_fit_details(self):
        job, directory, stage = self._reviewed_fit()
        report = {"message": "success", "chi2_ndf": 1.01, "iterations": 8, "crval": [39.97, -58.60],
                  "images": {"image_1": {"residual": "/arc/projects/qa/private.fits"}},
                  "models": {"center": {
                      "model_type": "point model", "ra": 39.972, "dec": -58.601,
                      "shared": {"center": {"value": [0, -0.5], "uncertainty": [0.02, 0.01], "units": "arcsec"},
                                 "q": {"value": None, "uncertainty": None}, "external": {"value": 37}},
                      "per_image": {"image_1": {"flux": {"value": 5.2, "uncertainty": None, "units": "flux"}},
                                    "/arc/private": {"flux": {"value": 12}}}},
                      "/arc/foreign": {"model_type": "hidden", "ra": 10, "dec": 12}}}
        self._write_fit_report(directory, stage, report)
        hdr = {"Authorization": "Bearer " + "x" * 40, "x-candiapl-issuer": "issuer", "x-candiapl-subject": "owner"}
        app = create_app(root=self.root, token="x" * 40, start_workers=False)
        with TestClient(app) as client:
            path = f"/api/jobs/{job}"
            self.assertEqual(client.get(path).status_code, 401)
            foreign = client.get(path, headers={**hdr, "x-candiapl-subject": "foreign"})
            self.assertEqual(foreign.status_code, 404)
            self.assertNotIn("success", foreign.text)
            received = client.get(path, headers=hdr)
        self.assertEqual(received.status_code, 200)
        self.assertNotIn("/arc/", received.text)
        owner_summary = received.json()["slices"][0]["fitSummaries"][0]
        self.assertEqual(owner_summary, {
            "taskId": "AstroPhot", "fitMessage": "success", "fitExitReason": "optimizer_success", "chi2Ndf": 1.01, "iterations": 8,
            "tangentOriginDeg": [39.97, -58.60], "models": [{
                "name": "center", "modelType": "point model", "positionDeg": [39.972, -58.601],
                "shared": {"center": {"value": [0, -0.5], "uncertainty": [0.02, 0.01], "units": "arcsec"}},
                "perImage": [{"name": "image_1", "parameters": {"flux": {"value": 5.2, "uncertainty": None, "units": "flux"}}}],
            }],
        })
        self.assertNotIn("converged", owner_summary)

    def test_immobility_failure_missing_and_wrong_receipt_never_become_reported_success(self):
        job, directory, stage = self._reviewed_fit()
        messages = (
            ("success by immobility. Could not find step to improve Chi^2. Convergence not guaranteed", True),
            ("success by immobility. Convergence not guaranteed", True),
            ("fail. Maximum iterations", False),
            ("No parameters to optimize. Exiting fit", False),
        )
        for (message, warned), reason in zip(messages, ("immobility", "immobility", "iteration_limit", "no_parameters"), strict=True):
            with self.subTest(message=message):
                report = {"message": message, "chi2_ndf": 8.93549, "iterations": 2,
                          "crval": [360, -58.6], "models": {"masked": {"ra": True, "dec": 4, "shared": {"q": {"value": False}}}}}
                self._write_fit_report(directory, stage, report)
                summary = self.store.get(self.owner, job)["slices"][0]["fitSummaries"][0]
                self.assertEqual(summary["fitMessage"], message)
                self.assertEqual(summary["fitExitReason"], reason)
                self.assertEqual("warning" in summary, warned)
                for key in ("converged", "tangentOriginDeg", "models"):
                    self.assertNotIn(key, summary)
        for flag in (True, False, None, 1, "true"):
            self._write_fit_report(directory, stage, {"message": "success", "fit_converged": flag})
            summary = self.store.get(self.owner, job)["slices"][0]["fitSummaries"][0]
            self.assertEqual(summary["fitExitReason"], "optimizer_success")
            if type(flag) is bool:
                self.assertIs(summary["converged"], flag)
            else:
                self.assertNotIn("converged", summary)
        report = {"message": "success /arc/owner/private", "crval": [None, -58.6], "chi2_ndf": 0, "iterations": 0}
        self._write_fit_report(directory, stage, report)
        missing = {"taskId": "AstroPhot", "chi2Ndf": 0, "iterations": 0}
        self.assertEqual(self.store.get(self.owner, job)["slices"][0]["fitSummaries"], [missing])
        report = {"message": "success", "crval": [39.9, -58.6], **{"chi2_ndf": 0, "iterations": 0}}
        self._write_fit_report(directory, stage, report, request_hash="b" * 64)
        self.assertEqual(self.store.get(self.owner, job)["slices"][0]["fitSummaries"], [missing])
        self._write_fit_report(directory, stage, report)
        private_json(directory / "AstroPhot.state.json", {**stage, "tool": {**stage["tool"], "contractHash": "b" * 64}})
        self.assertEqual(self.store.get(self.owner, job)["slices"][0]["fitSummaries"], [missing])
        private_json(directory / "AstroPhot.state.json", {**stage, "status": "running"})
        self.assertNotIn("fitSummaries", self.store.get(self.owner, job)["slices"][0])
        private_json(directory / "AstroPhot.state.json", {**stage, "tool": None})
        private_json(directory / "AstroPhot.outputs.json", {"results": {"fit_converged": False}})
        self.assertEqual(self.store.get(self.owner, job)["slices"][0]["fitSummaries"], [
            {"taskId": "AstroPhot", "converged": False},
        ])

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
