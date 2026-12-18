"""Read-only mounted login link contract; ASGI TestClient never contacts CADC."""
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from fastapi.testclient import TestClient
from trail.service import create_app
from yaml import safe_load

STAGING = {
    "TRAIL_BASE_PATH": "/launch/trail",
    "TRAIL_UI_SESSION_PATH": "/api/pipeline-builder/session",
    "TRAIL_UI_LOGIN_PATH": "/api/auth/cadc/login",
    "TRAIL_UI_API_PATH": "/api/pipeline-builder",
    "TRAIL_UI_JOBS_PATH": "/api/pipeline-builder/jobs",
    "TRAIL_UI_TOOLS_PATH": "/tools",
    "TRAIL_UI_OUTPUT_PATH": "/workspace",
    "TRAIL_INTEGRATIONS": "",
}

class DormantAutofill:
    async def close(self):
        pass

class GatewaySignInTests(unittest.TestCase):
    def setup_app(self, temp):
        # No lifespan worker, no fixture token use, no provider call.
        return create_app(root=Path(temp), token="inert-local-test-token!" * 2, start_workers=False, autofill=DormantAutofill())

    def test_exact_staging_config_produces_a_hidden_same_mount_action(self):
        compose = Path(__file__).resolve().parents[1] / 'deploy/arbutus/compose.yaml'
        settings = safe_load(compose.read_text(encoding='utf8'))['services']['trail']['environment']
        for name in set(STAGING) - {'TRAIL_INTEGRATIONS'}:
            self.assertEqual(settings[name], STAGING[name], name)
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, STAGING), TestClient(self.setup_app(temp)) as ui:
            for path in ("/", "/launch/trail", "/launch/trail/"):
                html = ui.get(path + "?returnTo=https://wrong.invalid&secret=private-value",
                              headers={"X-Forwarded-Prefix": "//wrong.invalid"}).text
                a = re.search(r'<a id="gateway-sign-in"[^>]+href="([^"]+)"[^>]+hidden>', html)
                self.assertIsNotNone(a)
                url = urlsplit(a.group(1))
                self.assertEqual((url.scheme,url.netloc,url.path,url.fragment),("", "", "/api/auth/cadc/login",""))
                self.assertEqual(parse_qs(url.query), {"returnTo": ["/launch/trail/"]})
                self.assertIn('data-session-path="/api/pipeline-builder/session"', html)
                self.assertNotIn("wrong.invalid", html)
                self.assertNotIn("private-value", html)
                self.assertNotIn("inert-local-test-token", html)
            self.assertEqual(ui.get("/api/jobs").status_code, 401)

    def test_standalone_or_opt_out_leaves_navigation_unchanged(self):
        environment = {**STAGING, "TRAIL_UI_LOGIN_PATH": "", "TRAIL_UI_SESSION_PATH": ""}
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,environment), TestClient(self.setup_app(temp)) as ui:
            self.assertNotIn("gateway-sign-in", ui.get("/").text)
            self.assertIn('href="/tools"', ui.get("/").text)

    def test_gateway_rejects_external_target_or_missing_session_endpoint(self):
        for value in ("https://wrong.invalid", "//wrong.invalid", "/../login", "/api/login?next=elsewhere",
                      "/api/login#other", "/api/%2Flogin", '/api/login"'):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,{**STAGING,"TRAIL_UI_LOGIN_PATH":value}):
                with self.assertRaisesRegex(RuntimeError, "fixed same-origin URL path"):
                    self.setup_app(temp)
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ,{**STAGING,"TRAIL_UI_SESSION_PATH":""}):
            with self.assertRaisesRegex(RuntimeError, "requires TRAIL_UI_SESSION_PATH"):
                self.setup_app(temp)
