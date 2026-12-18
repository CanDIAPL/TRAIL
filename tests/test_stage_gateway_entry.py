"""Gateway boot safety in ordinary TRAIL; no SILKEN package required."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from trail.service import create_app

class OrdinaryGatewayActivation(unittest.TestCase):
    def test_new_stage_session_handoff_does_not_install_a_hold_authority(self):
        opts = {"TRAIL_UI_SESSION_PATH":"/api/pipeline-builder/session",
                "TRAIL_UI_LOGIN_PATH":"/api/auth/cadc/login"}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,opts):
            app=create_app(root=Path(tmp),token="synthetic-ordinary-test-token"+"*"*20,start_workers=False)
            with patch("trail.service.catalog", side_effect=AssertionError("this test does not start a runner or resolve a registry")):
                c=TestClient(app)
                page=c.get("/launch/trail/").text
                self.assertIn('data-session-path="/api/pipeline-builder/session"',page)
                self.assertIn('href="/api/auth/cadc/login?returnTo=%2Flaunch%2Ftrail%2F"',page)
                self.assertEqual(c.get("/api/run-access").status_code,404)
                self.assertEqual(c.post("/api/jobs",json={}).status_code,401)
                self.assertEqual(c.get("/api/jobs").status_code,401)

    def test_workers_cannot_restart_an_opted_in_hold_instance(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp)/"not-created"
            with self.assertRaisesRegex(RuntimeError,"explicit private state root and no workers"):
                create_app(root=root,source_stage_authority=object(),start_workers=True)
            self.assertFalse(root.exists())
