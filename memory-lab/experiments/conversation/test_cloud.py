"""Compile the real request adapter with an in-memory fake transport, never a test key."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from run import ACCEPTANCE


class CloudRequestTests(unittest.TestCase):
    def test_serialization_quota_errors_and_connection_reuse(self):
        here = Path(__file__).resolve().parent
        desk = here.parents[1] / "desk"
        ACCEPTANCE.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ACCEPTANCE) as tmp:
            check = Path(tmp) / "cloud-test"
            subprocess.run([
                "swiftc", "-swift-version", "5", "-warnings-as-errors", "-D", "CLOUD_OFFLINE_TEST",
                desk / "ModelCatalog.swift", desk / "Cloud.swift", here / "CloudOffline.swift",
                "-o", check,
            ], check=True, timeout=90)
            subprocess.run([check], check=True, timeout=20, stdout=subprocess.DEVNULL)
