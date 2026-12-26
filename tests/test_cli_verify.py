"""Standard-library-only tests for verify output safety and atomic publication."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))


def _load_cli_without_agent_dependencies():
    """Load the real CLI/profile/hypothesis modules without LangChain or dotenv."""
    saved = {name: sys.modules.get(name) for name in ("thermolit", "thermolit.config")}
    package = types.ModuleType("thermolit")
    package.__path__ = [str(SRC / "thermolit")]
    config = types.ModuleType("thermolit.config")
    config.LOG_LEVEL = "INFO"
    config.NUM_FOLLOWUP_QUERIES = 2
    config.SEARCH_TOP_K = 3
    try:
        sys.modules["thermolit"] = package
        sys.modules["thermolit.config"] = config
        spec = importlib.util.spec_from_file_location(
            "_thermolit_cli_under_test", SRC / "thermolit" / "cli.py"
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        for name, previous in saved.items():
            if previous is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = previous


cli = _load_cli_without_agent_dependencies()


class TestVerifyOutput(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.results = self.root / "measurements.json"
        self.hypotheses = self.root / "hypotheses.json"
        self.results.write_text(
            json.dumps({"measurements": {"S": 2e-4, "sigma": 1e5, "T_K": 300}}),
            encoding="utf-8",
        )
        self.hypotheses.write_text(
            json.dumps({"hypotheses": [{
                "id": "H1",
                "statement": "Seebeck exceeds threshold",
                "criteria": [{"var": "S", "op": ">", "value": 1e-4}],
            }]}),
            encoding="utf-8",
        )

    def invoke(self, *extra):
        argv = [
            "thermolit", "--verify", str(self.results),
            "--hypotheses", str(self.hypotheses), *extra,
        ]
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", argv), contextlib.chdir(self.root), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli.main()
        return code, stdout.getvalue(), stderr.getvalue()

    def test_default_output_is_derived_and_complete(self):
        code, stdout, stderr = self.invoke()
        output = self.root / "measurements_verification.json"
        self.assertEqual(code, 0, stderr)
        self.assertIn(output.name, stdout)
        payload = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(payload["evaluations"][0]["status"], "supported")
        self.assertEqual(payload["measurements"]["S"], 2e-4)
        self.assertTrue(self.hypotheses.exists())

    def test_existing_default_output_is_not_overwritten(self):
        output = self.root / "measurements_verification.json"
        output.write_text("original evidence", encoding="utf-8")
        code, _, stderr = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("--force", stderr)
        self.assertEqual(output.read_text(encoding="utf-8"), "original evidence")
        self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_explicit_output_path(self):
        output = self.root / "reports" / "custom.json"
        output.parent.mkdir()
        code, _, stderr = self.invoke("--verify-output", str(output))
        self.assertEqual(code, 0, stderr)
        self.assertTrue(output.exists())
        self.assertFalse((self.root / "measurements_verification.json").exists())

    def test_explicit_output_also_requires_force(self):
        output = self.root / "custom.json"
        output.write_text("keep", encoding="utf-8")
        code, _, stderr = self.invoke("--verify_output", str(output))
        self.assertEqual(code, 2)
        self.assertIn("--force", stderr)
        self.assertEqual(output.read_text(encoding="utf-8"), "keep")

    def test_force_replaces_existing_output(self):
        output = self.root / "custom.json"
        output.write_text("old", encoding="utf-8")
        code, _, stderr = self.invoke("--verify_output", str(output), "--force")
        self.assertEqual(code, 0, stderr)
        self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["evaluations"][0]["id"], "H1")

    def test_failed_atomic_write_preserves_existing_output(self):
        output = self.root / "custom.json"
        output.write_text("old", encoding="utf-8")
        with patch.object(cli.json, "dump", side_effect=RuntimeError("serialization failed")):
            with self.assertRaises(RuntimeError):
                cli._write_json_atomic(output, {"new": True}, force=True)
        self.assertEqual(output.read_text(encoding="utf-8"), "old")
        self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_no_clobber_is_enforced_at_publication(self):
        output = self.root / "custom.json"
        with patch.object(cli.os, "link", side_effect=FileExistsError):
            with self.assertRaises(FileExistsError):
                cli._write_json_atomic(output, {"new": True})
        self.assertFalse(output.exists())
        self.assertEqual(list(self.root.glob(".*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
