import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from trail.adapters import StepCancelled, dispatch
from trail.cleanup import cancel_remote_step
from trail.metadata import ValidationError
from trail.registry import Adapter, Integration, Preset, catalog, enabled_integrations, integration_health, port, preset_catalog
from trail.security import private_json
from trail.service import create_app
from trail.workflows import validate_job
from test_api import example_job


def compute(parameters, value):
    return {"result": value + 1}


def prepared(request, entries):
    return {"fromInstalledPreset": request["pipeline"]}


ENTRY = Adapter("test.numeric.v1", compute, "Numeric tool", (port("value", dtype="number"),), (port("result", dtype="number"),))


class Provider:
    def __init__(self, name, integration):
        self.name = name
        self.integration = integration

    def load(self):
        return lambda: self.integration


def providers(*values):
    return lambda *, group: list(values) if group == "candiapl.trail.integrations" else []


class IntegrationTests(unittest.TestCase):
    def test_unconfigured_core_does_not_import_silken(self):
        environment = {k: v for k, v in os.environ.items() if not k.startswith("TRAIL_")}
        code = "from trail.registry import catalog, preset_catalog, integration_health; import sys; assert 'example.numeric.scale.v1' in catalog(); assert not preset_catalog(); assert integration_health() == {'integrations': {}}; assert not any(n.startswith('trail.integrations.silken') for n in sys.modules)"
        result = subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True, timeout=15, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_requests_cannot_enable_a_disabled_preset(self):
        with patch.dict(os.environ, {"TRAIL_INTEGRATIONS": ""}):
            for extra in ({}, {"integrations": ["silken"]}, {"module": "trail.integrations.silken"}):
                with self.subTest(extra=extra), self.assertRaisesRegex(ValidationError, "not enabled"):
                    validate_job({**example_job(), **extra})

    def test_installed_integration_registers_its_own_preset(self):
        integration = Integration("other", (ENTRY,), (Preset("numeric", prepared),))
        with patch.dict(os.environ, {"TRAIL_INTEGRATIONS": "other"}), patch("trail.registry.importlib.metadata.entry_points", side_effect=providers(Provider("other", integration))):
            self.assertEqual(set(catalog()), {ENTRY.id})
            self.assertEqual(set(preset_catalog()), {"numeric"})
            self.assertEqual(validate_job({"pipeline": "numeric"}), {"fromInstalledPreset": "numeric"})
            self.assertEqual(integration_health(), {"integrations": {"other": {"ready": True}}})

    def test_unknown_duplicate_and_mismatched_providers_are_rejected(self):
        integration = Integration("other", (ENTRY,))
        cases = [
            ("missing", []),
            ("other,other", [Provider("other", integration)]),
            ("other", [Provider("other", integration), Provider("other", integration)]),
            ("other", [Provider("other", Integration("mismatch"))]),
            ("os.system", []),
        ]
        for selection, values in cases:
            with self.subTest(selection=selection), patch.dict(os.environ, {"TRAIL_INTEGRATIONS": selection}), patch("trail.registry.importlib.metadata.entry_points", side_effect=providers(*values)), self.assertRaises(RuntimeError):
                enabled_integrations()

    def test_registration_rejects_ambiguous_ports_signatures_and_health_aliases(self):
        bad_adapter = replace(ENTRY, outputs=(port("value", dtype="number"),))
        bad_cancel = replace(ENTRY, cancel=lambda **kwargs: "cancelled")
        cases = [
            (Integration("other", (ENTRY, ENTRY)), catalog),
            (Integration("other", (bad_adapter,)), catalog),
            (Integration("other", (bad_cancel,)), catalog),
            (Integration("other", presets=(Preset("numeric", prepared), Preset("numeric", prepared))), preset_catalog),
            (Integration("other", health_aliases=("status",)), enabled_integrations),
        ]
        for integration, lookup in cases:
            with self.subTest(integration=integration), patch.dict(os.environ, {"TRAIL_INTEGRATIONS": "other"}), patch("trail.registry.importlib.metadata.entry_points", side_effect=providers(Provider("other", integration))), self.assertRaises((RuntimeError, ValidationError)):
                lookup()

    def test_generic_remote_cleanup_uses_registered_handler_and_exact_identity(self):
        calls = []
        def cancel(*, state, identity):
            calls.append((state["id"], identity))
            return "cancelled"
        entry = replace(ENTRY, cancel=cancel)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "numeric.state.json"
            private_json(path, {"id": "owned-numeric-step", "adapter": entry.id, "status": "running"})
            identity = {"issuer": "independent-gateway", "subject": "owner"}
            with patch("trail.cleanup.catalog", return_value={entry.id: entry}):
                self.assertTrue(cancel_remote_step(path, identity, status="cancelled"))
            self.assertEqual(calls, [("owned-numeric-step", identity)])
            self.assertEqual(json.loads(path.read_text())["remoteCleanup"], "confirmed")

    def test_missing_remote_cleanup_handler_is_explicitly_unconfirmed(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "numeric.state.json"
            for entries in ({}, {ENTRY.id: ENTRY}):
                private_json(path, {"id": "owned-numeric-step", "adapter": ENTRY.id, "status": "running"})
                with patch("trail.cleanup.catalog", return_value=entries):
                    self.assertFalse(cancel_remote_step(path, {"issuer": "issuer", "subject": "owner"}))
                state = json.loads(path.read_text())
                self.assertEqual(state["id"], "owned-numeric-step")
                self.assertEqual(state["remoteCleanup"], "unconfirmed")

    def test_generic_cancel_marker_prevents_local_callable(self):
        calls = []
        def compute_spy(parameters, value):
            calls.append(value)
            return {"result": value + 1}
        entry = replace(ENTRY, callable=compute_spy)
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp) / "slice-00000"
            directory.mkdir()
            (directory / "cancel").touch()
            with patch.dict(os.environ, {"TRAIL_SLICE_DIR": str(directory)}), patch("trail.registry.catalog", return_value={entry.id: entry}):
                with self.assertRaises(StepCancelled):
                    dispatch(entry.id, {"taskId": "numeric"}, {"value": 1})
            self.assertEqual(calls, [])
            self.assertEqual(json.loads((directory / "numeric.state.json").read_text())["status"], "cancelled")


class GatewayConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.environment = patch.dict(os.environ, {"TRAIL_INTEGRATIONS": "", "TRAIL_UI_JOBS_PATH": "", "TRAIL_UI_API_PATH": "", "TRAIL_UI_SESSION_PATH": "", "TRAIL_UI_OUTPUT_PATH": "", "TRAIL_UI_TOOLS_PATH": ""})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def app(self):
        return create_app(root=Path(self.temp.name), token="t" * 40, start_workers=False)

    def test_default_service_is_generic_and_does_not_publish_gateway_or_token(self):
        with TestClient(self.app()) as client:
            health = client.get("/healthz").json()
            self.assertEqual(health["status"], "ok")
            self.assertEqual(health["integrations"], {})
            self.assertNotIn("callbacksConfigured", health)
            page = client.get("/").text
            self.assertIn('data-jobs-path=""', page)
            self.assertIn('id="tab-wrappers"', page)
            self.assertIn('id="tab-runs"', page)
            for private in ("t" * 40, "SILKEN", "AstroPhot", "/pipeline-builder", "__NAVIGATION__"):
                self.assertNotIn(private, page)

    def test_gateway_routes_are_deployment_only_fixed_same_origin_paths(self):
        settings = {"TRAIL_UI_JOBS_PATH": "/api/pipeline-builder/jobs", "TRAIL_UI_API_PATH": "/api/pipeline-builder", "TRAIL_UI_SESSION_PATH": "/api/session", "TRAIL_UI_OUTPUT_PATH": "/workspace", "TRAIL_UI_TOOLS_PATH": "/tools"}
        with patch.dict(os.environ, settings), TestClient(self.app()) as client:
            page = client.get("/?jobs_path=https://other.invalid", headers={"X-Trail-Jobs-Path": "https://other.invalid"}).text
            self.assertIn('data-jobs-path="/api/pipeline-builder/jobs"', page)
            self.assertNotIn('href="/pipeline-builder"', page)
            self.assertIn('data-api-path="/api/pipeline-builder"', page)
            self.assertIn('data-session-path="/api/session"', page)
            self.assertIn('data-output-path="/workspace"', page)
            self.assertIn('href="/tools"', page)
            self.assertNotIn("other.invalid", page)
            self.assertEqual(client.get("/api/jobs").status_code, 401)
        for setting in settings:
            for value in ("https://other.invalid", "//other.invalid", "/api/../jobs", "/api/%2fjobs", "/api/jobs?token=secret", '/api/jobs" onload="bad', "/api\\jobs", "/api/jobs#fragment"):
                with self.subTest(setting=setting, value=value), patch.dict(os.environ, {setting: value}), self.assertRaises(RuntimeError):
                    self.app()

    def test_enabled_silken_reports_compatible_readiness_without_gating_core(self):
        with patch.dict(os.environ, {"TRAIL_INTEGRATIONS": "silken", "TRAIL_CALLBACK_URL": "", "TRAIL_CALLBACK_TOKEN": ""}), TestClient(self.app()) as client:
            health = client.get("/healthz").json()
            self.assertEqual(health["status"], "ok")
            self.assertEqual(health["integrations"], {"silken": {"ready": False}})
            self.assertFalse(health["callbacksConfigured"])


if __name__ == "__main__":
    unittest.main()
