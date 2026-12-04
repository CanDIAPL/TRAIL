"""Real Butler/qgraph integration with a deterministic HTTP worker double.

These tests prove orchestration and scoping; they do not claim a real AstroPhot
fit or CANFAR session. Staging smoke tests cover those external systems.
"""

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from trail.jobs import JobStore
from trail.orchestrator import run_slice
from trail.security import owner_key
from test_api import example_job, generic_job


class RealPipetaskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.calls = []
        self.steps = {}
        self.fail_cutout = False
        self.external_step = None
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def response(self, value):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps(value).encode())

            def do_POST(self):
                if self.path != "/api/trail/service/steps":
                    self.send_error(404)
                    return
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.headers.get("Authorization") != "Bearer " + "b" * 40:
                    self.send_error(401)
                    return
                outer.calls.append(body)
                step_id = "step-" + str(len(outer.calls))
                outer.steps[step_id] = body
                self.response({"id": step_id, "status": "pending"})

            def do_GET(self):
                if not self.path.startswith("/api/trail/service/steps/"):
                    self.send_error(404)
                    return
                step_id = self.path.split("/")[-1]
                body = outer.steps[step_id]
                cutout = body["adapter"] == "candiapl.cutout.v1"
                if cutout and outer.fail_cutout:
                    self.response({"id": step_id, "status": "failed"})
                    return
                output = {"step_id": step_id, "target": body["target"], "files": [], "provenance": {"testDouble": True}}
                if not cutout:
                    # The dependency must carry the actual preceding step output.
                    assert body["inputs"]["cube"]["target"] == body["target"]
                    assert body["inputs"]["cube"]["step_id"] == (outer.external_step or "step-1")
                    output["parameters"] = {"chi2_ndf": 1.0}
                self.response({"id": step_id, "status": "completed", "outputs": {"cube" if cutout else "fit": output}, "artifacts": []})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.env = patch.dict(os.environ, {"TRAIL_CALLBACK_URL": f"http://127.0.0.1:{self.server.server_port}", "TRAIL_CALLBACK_TOKEN": "b" * 40, "TRAIL_POLL_SECONDS": "0.01"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.server.shutdown()
        self.server.server_close()
        self.temp.cleanup()

    def execute(self, payload=None):
        store = JobStore(self.root)
        owner = owner_key("cadc", "mike")
        job = store.create(owner, {"issuer": "cadc", "subject": "mike"}, payload or example_job())
        row = dict(store.row(owner, job["id"]))
        run_slice(store, row, 0)
        result = store.get(owner, job["id"])
        self.logs = list((self.root / job["id"]).glob("slice-*/attempt-*/worker.log"))
        return result["slices"][0]

    def test_real_qgraph_executes_cutout_before_fit_and_records_outputs(self):
        result = self.execute()
        logs = "\n".join(path.read_text() for path in self.logs)
        self.assertEqual(result["status"], "completed", logs)
        self.assertEqual([entry["adapter"] for entry in self.calls], ["candiapl.cutout.v1", "astrophot.joint.v1"])
        self.assertIn("fit", result["outputs"]["astrophot"])
        self.assertEqual(len(list(self.root.glob("*/slice-*/attempt-*/pipeline.qgraph"))), 1)
        self.assertIn("2 quanta", logs)

    def test_failed_cutout_never_starts_downstream_astrophot(self):
        self.fail_cutout = True
        result = self.execute()
        self.assertEqual(result["status"], "failed")
        self.assertEqual([entry["adapter"] for entry in self.calls], ["candiapl.cutout.v1"])
        self.assertEqual(result["steps"]["astrophot"]["status"], "pending")

    def test_generic_graph_ingests_external_input_and_executes_named_task(self):
        payload = generic_job()
        original = example_job()
        target = original["targets"][0]
        self.external_step = "owned-prior-cutout"
        payload["slices"][0]["inputs"]["photometry"]["cube"] = {"step_id": self.external_step, "target": target}
        payload["slices"][0]["parameters"] = {"photometry": {"target": target, "cutout": original["cutout"], "astrophot": original["astrophot"]}}
        result = self.execute(payload)
        logs = "\n".join(path.read_text() for path in self.logs)
        self.assertEqual(result["status"], "completed", logs)
        self.assertEqual([entry["adapter"] for entry in self.calls], ["astrophot.joint.v1"])
        self.assertEqual(self.calls[0]["inputs"]["cube"]["step_id"], self.external_step)
        self.assertIn("photometry", result["steps"])
        self.assertIn("fit", result["outputs"]["photometry"])


if __name__ == "__main__":
    unittest.main()
