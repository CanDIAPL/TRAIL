"""The published Python package and public service identify the same release."""
from pathlib import Path
import tempfile
import tomllib
import unittest

from fastapi.testclient import TestClient

from trail import __version__
from trail.service import create_app


class VersionTests(unittest.TestCase):
    def test_package_runtime_and_public_api_versions_match(self):
        root = Path(__file__).resolve().parents[1]
        declared = tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"]
        self.assertEqual(__version__, declared)
        with tempfile.TemporaryDirectory() as directory:
            app = create_app(root=Path(directory), token="x" * 40, start_workers=False)
            with TestClient(app) as client:
                for route in ("/healthz", "/api/build-info"):
                    with self.subTest(route=route):
                        response = client.get(route)
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.json()["version"], declared)


if __name__ == "__main__":
    unittest.main()
