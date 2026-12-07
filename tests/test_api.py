import copy
import html
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from trail import __version__
from trail.jobs import validate_job
from trail.metadata import ValidationError
from trail.service import create_app
from trail.registry import catalog


def example_job():
    return {"schemaVersion": 1, "pipeline": "astrophot", "name": "M51 test", "targets": [{"id": "row-1", "ra": 202.4696, "dec": 47.1952, "width_arcsec": 60, "height_arcsec": 40}], "cutout": {"images": [{"type": "hips", "hips_id": "CDS/P/PanSTARRS/DR1/g"}], "pixels": 256}, "astrophot": {"models": [{"name": "galaxy", "type": "sersic galaxy model"}], "calibration": {"mode": "estimated", "acknowledged": True, "psf_fwhm_arcsec": 1.2}}}


def generic_job():
    adapter = catalog()["astrophot.joint.v1"]
    task = {"id": "photometry", "adapter": adapter.id, "inputs": list(adapter.inputs), "outputs": list(adapter.outputs)}
    return {"schemaVersion": 1, "pipeline": {"id": "reuse_images", "tasks": [task], "connections": [], "externalInputs": [{"task": "photometry", "input": "cube"}]}, "slices": [{"id": "object-1", "inputs": {"photometry": {"cube": {"step_id": "owned-cutout", "target": {"id": "object-1"}}}}}]}


class ApiTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {"TRAIL_INTEGRATIONS": "silken"})
        environment.start()
        self.addCleanup(environment.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.token = "test-token-" + "a" * 40
        self.headers = {"Authorization": "Bearer " + self.token, "x-candiapl-subject": "mike", "x-candiapl-issuer": "cadc"}
        self.app = create_app(root=Path(self.temp.name), token=self.token, start_workers=False)
        self.client = TestClient(self.app)

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def test_identity_cannot_be_spoofed_without_token(self):
        result = self.client.post("/api/jobs", json=example_job(), headers={"x-candiapl-subject": "mike", "x-candiapl-issuer": "cadc"})
        self.assertEqual(result.status_code, 401)
        self.assertEqual(self.client.get("/api/adapters").status_code, 401)

    def test_activation_health_reports_the_deployed_source(self):
        with patch.dict(os.environ, {"TRAIL_BUILD_COMMIT": "a" * 40, "TRAIL_EXECUTOR": "pipetask", "TRAIL_CALLBACK_URL": "https://silken.example/workspace", "TRAIL_CALLBACK_TOKEN": "b" * 40}):
            health = self.client.get("/healthz").json()
            self.assertEqual(health["status"], "ok")
            self.assertEqual(health["build_commit"], "a" * 40)
            self.assertEqual(health["executor"], "pipetask")
            self.assertTrue(health["callbacksConfigured"])
            build = self.client.get("/api/build-info").json()
            self.assertEqual(build["commit"], health["build_commit"])
            self.assertEqual(build["name"], "TRAIL")
            self.assertEqual(build["fullName"], "Task Routing, Automation, and Integration Layer")

    def test_other_owner_cannot_read_cancel_or_enumerate(self):
        submitted = self.client.post("/api/jobs", headers=self.headers, json=example_job())
        self.assertEqual(submitted.status_code, 202, submitted.text)
        job_id = submitted.json()["id"]
        other = {**self.headers, "x-candiapl-subject": "other"}
        for method in (self.client.get, self.client.delete):
            self.assertEqual(method(f"/api/jobs/{job_id}", headers=other).status_code, 404)
        self.assertEqual(self.client.get("/api/jobs", headers=other).json(), {"jobs": []})
        own = self.client.get(f"/api/jobs/{job_id}", headers=self.headers)
        self.assertEqual(len(own.json()["slices"]), 1)
        self.assertEqual(own.headers["cache-control"], "no-store")

    def test_bulk_preserves_each_coordinate_even_when_repeated(self):
        payload = example_job()
        payload["targets"].append({**payload["targets"][0], "id": "row-2"})
        result = self.client.post("/api/jobs", headers=self.headers, json=payload)
        self.assertEqual(len(result.json()["slices"]), 2)
        self.assertEqual(result.json()["counts"]["queued"], 2)

    def test_bounds_and_estimate_acknowledgement(self):
        for key, value in [("ra", 360), ("dec", 91), ("width_arcsec", 0), ("height_arcsec", 99999)]:
            payload = example_job()
            payload["targets"][0][key] = value
            with self.subTest(key=key):
                self.assertEqual(self.client.post("/api/jobs", headers=self.headers, json=payload).status_code, 400)
        payload = example_job()
        payload["astrophot"]["calibration"]["acknowledged"] = False
        self.assertEqual(self.client.post("/api/jobs", headers=self.headers, json=payload).status_code, 400)

    def test_malformed_and_oversized_json_are_rejected(self):
        malformed = self.client.post("/api/compile", headers=self.headers, content="{broken")
        self.assertEqual(malformed.status_code, 400)
        oversized = self.client.post("/api/compile", headers=self.headers, content="x" * 1_048_577)
        self.assertEqual(oversized.status_code, 413)

    def test_compiler_rejects_code_and_returns_source(self):
        request = {"schemaVersion": 1, "task": {"id": "cutout", "adapter": "candiapl.cutout.v1", "inputs": [], "outputs": [{"name": "cube", "type": "object"}]}}
        result = self.client.post("/api/compile", json=request, headers=self.headers)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIn("class CutoutTask", result.json()["source"])
        request["task"]["source"] = "import os; os.system('id')"
        self.assertEqual(self.client.post("/api/compile", json=request, headers=self.headers).status_code, 400)

    def test_job_idempotency_is_owner_scoped_and_body_bound(self):
        headers = {**self.headers, "Idempotency-Key": "click-123"}
        first = self.client.post("/api/jobs", headers=headers, json=example_job())
        repeated = self.client.post("/api/jobs", headers=headers, json=example_job())
        self.assertEqual(first.json()["id"], repeated.json()["id"])
        changed = example_job()
        changed["targets"][0]["ra"] = 12
        self.assertEqual(self.client.post("/api/jobs", headers=headers, json=changed).status_code, 409)
        other = {**headers, "x-candiapl-subject": "other"}
        self.assertNotEqual(first.json()["id"], self.client.post("/api/jobs", headers=other, json=example_job()).json()["id"])

    def test_public_homepage_has_no_outputs_and_static_assets_work(self):
        self.client.post("/api/jobs", headers=self.headers, json=example_job())
        for prefix in ("/launch/trail",):
            for ending in ("", "/"):
                page = self.client.get(prefix + ending, follow_redirects=False)
                self.assertEqual(page.status_code, 200)
                self.assertNotIn("M51 test", page.text)
                self.assertIn(f'<h1><img class="brand-mark" src="{prefix}/assets/trail-wordmark-dark-800.png" alt="TRAIL" width="800" height="267"></h1>', page.text)
                self.assertIn("Task Routing, Automation, and Integration Layer", page.text)
                self.assertIn(f'href="{prefix}/assets/app.css"', page.text)
                self.assertIn("script-src 'self'", page.headers["content-security-policy"])
            self.assertEqual(self.client.get(prefix + "/assets/app.css", follow_redirects=False).status_code, 200)
            self.assertEqual(self.client.get(prefix + "/assets/app.js", follow_redirects=False).status_code, 200)
            wordmark = self.client.get(prefix + "/assets/trail-wordmark-dark-800.png", follow_redirects=False)
            self.assertEqual(wordmark.status_code, 200)
            self.assertEqual(wordmark.headers["content-type"], "image/png")
            self.assertTrue(wordmark.content.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(self.client.get("/assets/app.js").status_code, 200)

    def test_landing_badge_uses_the_deployed_version_on_every_entry_route(self):
        routes = [
            ("/", {}),
            ("/launch/trail", {}),
            ("/launch/trail/", {}),
            ("/launch/version-test", {}),
            ("/launch/version-test/", {}),
            ("/", {"X-Forwarded-Prefix": "/launch/trail"}),
            ("/", {"X-Forwarded-Prefix": "/launch/version-test"}),
        ]
        for version in (__version__, "9.8.7+next", '9.8.7+<preview>"&'):
            with self.subTest(version=version), patch("trail.service.__version__", version), patch.dict(os.environ, {"TRAIL_BASE_PATH": "/launch/version-test"}):
                app = create_app(root=Path(self.temp.name) / "version-test", token=self.token, start_workers=False)
                with TestClient(app) as client:
                    self.assertEqual(client.get("/api/build-info").json()["version"], version)
                    self.assertEqual(client.get("/healthz").json()["version"], version)
                    expected_badge = f'<span class="version">{html.escape(version, quote=True)}</span>'
                    for route, headers in routes:
                        with self.subTest(route=route, headers=headers):
                            page = client.get(route, headers=headers, follow_redirects=False)
                            self.assertEqual(page.status_code, 200)
                            self.assertIn(expected_badge, page.text)
                            self.assertNotIn("__VERSION__", page.text)
                            self.assertEqual(page.headers["cache-control"], "no-store")

    def test_proxy_prefix_selects_only_recognized_assets_and_never_authenticates(self):
        for prefix in ("/launch/trail",):
            headers = {"X-Forwarded-Prefix": prefix}
            page = self.client.get("/", headers=headers, follow_redirects=False)
            self.assertEqual(page.status_code, 200)
            self.assertIn(f'src="{prefix}/assets/app.js"', page.text)
            self.assertEqual(self.client.get("/api/jobs", headers=headers).status_code, 401)
        for prefix in ("https://other.invalid", "//other.invalid", "/launch/trail/../other", '/launch/trail" bad="value'):
            page = self.client.get("/", headers={"X-Forwarded-Prefix": prefix})
            self.assertIn('href="/launch/trail/assets/app.css"', page.text)
            self.assertNotIn(prefix, page.text)

    def test_configured_prefix_keeps_canonical_route_available(self):
        with patch.dict(os.environ, {"TRAIL_BASE_PATH": "/launch/example"}):
            app = create_app(root=Path(self.temp.name) / "custom-config", token=self.token, start_workers=False)
        with TestClient(app) as client:
            root = client.get("/", follow_redirects=False)
            self.assertIn('href="/launch/example/assets/app.css"', root.text)
            canonical = client.get("/", headers={"X-Forwarded-Prefix": "/launch/trail"}, follow_redirects=False)
            self.assertIn('href="/launch/trail/assets/app.css"', canonical.text)
            self.assertEqual(client.get("/launch/trail/", follow_redirects=False).status_code, 200)
            self.assertEqual(client.get("/launch/example/", follow_redirects=False).status_code, 200)

    def test_summary_and_detail_pagination_keep_all_counts(self):
        payload = example_job()
        payload["targets"] = [{**payload["targets"][0], "id": str(i)} for i in range(7)]
        submitted = self.client.post("/api/jobs", headers=self.headers, json=payload).json()
        summaries = self.client.get("/api/jobs", headers=self.headers).json()["jobs"]
        self.assertNotIn("slices", summaries[0])
        self.assertEqual(summaries[0]["counts"]["queued"], 7)
        first = self.client.get("/api/jobs/" + submitted["id"] + "?offset=0&limit=3", headers=self.headers).json()
        second = self.client.get("/api/jobs/" + submitted["id"] + "?offset=3&limit=3", headers=self.headers).json()
        self.assertEqual(first["nextOffset"], 3)
        self.assertEqual(second["nextOffset"], 6)
        self.assertEqual(first["counts"]["queued"], 7)
        self.assertEqual([s["target"]["id"] for s in first["slices"]], ["0", "1", "2"])
        self.assertEqual([s["target"]["id"] for s in second["slices"]], ["3", "4", "5"])

    def test_generic_run_accepts_declared_graph_and_independent_slices(self):
        payload = generic_job()
        payload["slices"].append({**copy.deepcopy(payload["slices"][0]), "id": "object-2"})
        response = self.client.post("/api/jobs", headers=self.headers, json=payload)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(response.json()["pipeline"], "reuse_images")
        self.assertEqual(response.json()["totalSlices"], 2)
        self.assertEqual(response.json()["slices"][1]["target"], {"id": "object-2"})
        self.assertNotIn("parameters", response.json()["slices"][0])

    def test_generic_run_rejects_missing_untyped_and_undeclared_external_values(self):
        for values in ({}, {"cube": []}, {"cube": {}, "unknown": {}}):
            payload = generic_job()
            payload["slices"][0]["inputs"]["photometry"] = values
            with self.subTest(values=values):
                self.assertEqual(self.client.post("/api/jobs", headers=self.headers, json=payload).status_code, 400)

    def test_generic_run_cannot_change_installed_signature_or_identity(self):
        payload = generic_job()
        payload["pipeline"]["tasks"][0]["inputs"][0]["type"] = "string"
        self.assertEqual(self.client.post("/api/jobs", headers=self.headers, json=payload).status_code, 400)
        for key in ("identity", "jobId", "sliceId", "taskId"):
            payload = generic_job()
            payload["slices"][0]["parameters"] = {"photometry": {key: "forged"}}
            self.assertEqual(self.client.post("/api/jobs", headers=self.headers, json=payload).status_code, 400)

    def test_preset_marker_cannot_be_spoofed_by_generic_graph_id(self):
        payload = generic_job()
        payload["pipeline"]["id"] = "astrophot"
        generic = self.client.post("/api/jobs", headers=self.headers, json=payload)
        self.assertIsNone(generic.json()["preset"])
        preset = self.client.post("/api/jobs", headers=self.headers, json=example_job())
        self.assertEqual(preset.json()["preset"], "astrophot")
        payload["preset"] = "astrophot"
        self.assertEqual(self.client.post("/api/jobs", headers=self.headers, json=payload).status_code, 400)


if __name__ == "__main__":
    unittest.main()
