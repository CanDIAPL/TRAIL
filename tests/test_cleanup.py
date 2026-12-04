import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from trail.jobs import JobStore
from trail.orchestrator import JobManager
from trail.security import owner_key, private_json
from test_api import example_job


class CleanupRetryTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(os.environ, {"TRAIL_INTEGRATIONS": "silken"})
        environment.start()
        self.addCleanup(environment.stop)

    def test_failed_job_cleanup_is_owner_bound_and_retryable_without_new_science(self):
        with tempfile.TemporaryDirectory() as temp:
            store = JobStore(Path(temp))
            owner = owner_key("cadc", "mike")
            job = store.create(owner, {"issuer": "cadc", "subject": "mike"}, example_job())
            directory = store.root / job["id"] / "slice-00000"
            private_json(directory / "state.json", {"status": "failed"})
            private_json(directory / "status.json", {"status": "failed"})
            private_json(directory / "cutout.state.json", {"id": "owned-remote", "adapter": "candiapl.cutout.v1", "status": "running"})
            store.update(job["id"], "failed")
            self.assertIsNone(store.cancel(owner_key("cadc", "other"), job["id"]))
            manager = JobManager(store, concurrency=1)
            try:
                with patch.dict(os.environ, {"TRAIL_CALLBACK_URL": "https://silken.example", "TRAIL_CALLBACK_TOKEN": "x" * 40}), patch("trail.integrations.silken.adapters.upstream_json", side_effect=urllib.error.URLError("Offline")) as first:
                    self.assertTrue(store.cancel(owner, job["id"])["cleanupRequested"])
                    manager.tick()
                    manager.cleaning[job["id"]].result(timeout=2)
                    manager.tick()
                    self.assertEqual(first.call_args.kwargs["method"], "DELETE")
                after = store.get(owner, job["id"])
                self.assertTrue(after["slices"][0]["cleanupUnconfirmed"])
                self.assertEqual(after["slices"][0]["steps"]["cutout"]["id"], "owned-remote")
                with patch.dict(os.environ, {"TRAIL_CALLBACK_URL": "https://silken.example", "TRAIL_CALLBACK_TOKEN": "x" * 40}), patch("trail.integrations.silken.adapters.upstream_json", return_value={"status": "cancelled"}) as second:
                    store.cancel(owner, job["id"])
                    manager.tick()
                    manager.cleaning[job["id"]].result(timeout=2)
                    manager.tick()
                    self.assertEqual(second.call_args.kwargs["method"], "DELETE")
                    self.assertEqual(second.call_args.kwargs["owner_headers"], {"x-candiapl-issuer": "cadc", "x-candiapl-subject": "mike"})
                final = store.get(owner, job["id"])
                self.assertFalse(final["cleanupRequested"])
                self.assertNotIn("cleanupUnconfirmed", final["slices"][0])
                self.assertEqual(final["status"], "failed")
                self.assertFalse(list(directory.glob("attempt-*")))
            finally:
                manager.pool.shutdown(wait=True)


if __name__ == "__main__":
    unittest.main()
