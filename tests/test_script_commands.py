import json
import tempfile
import unittest
from pathlib import Path

from ota.program import resolve, resolve_command
from ota.scripts import (
    MAX_SCRIPT_INPUT_BYTES, MAX_SCRIPT_STDERR_BYTES, MAX_SCRIPT_STDOUT_BYTES, invoke_script,
)


class ScriptCommandTests(unittest.TestCase):
    def _metadata(self, script):
        dollar = "$"
        return {
            "protocol_version": "2.0",
            "workflow": {"switch": ["verify_installed"]},
            "commands": {
                "verify_installed": {
                    "file": script.name,
                    "args": [
                        "--entry", "verify_installed",
                        "--port", dollar + "{parameters.port}",
                        "--version", dollar + "{target_version}",
                    ],
                    "env": {"OTA_DEVICE_ID": dollar + "{device_id}"},
                }
            },
        }

    def _context(self):
        return {
            "task_id": "task-1",
            "operation_id": "op-1",
            "protocol_version": "2.0",
            "device_id": "dev-1",
            "target_version": {"version": "1.2.3"},
            "parameters": {"port": "tty0"},
            "last_accepted_ts": "",
        }

    def test_command_metadata_expands_and_invokes_without_shell(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            script = root / "adapter.py"
            script.write_text(
                "import json, os, sys\n"
                "ctx=json.load(sys.stdin)\n"
                "print(json.dumps({'task_id':ctx['task_id'],"
                "'operation_id':ctx['operation_id'],"
                "'protocol_version':'2.0','status':'SUCCESS',"
                "'timestamp':'2026-01-01T00:00:00+00:00','nonce':'n',"
                "'data':{'argv':sys.argv[1:],"
                "'env':os.environ['OTA_DEVICE_ID']}}))\n",
                encoding="utf-8",
            )
            spec = resolve(str(root), metadata=self._metadata(script))
            ctx = self._context()
            command = resolve_command(spec, "verify_installed", ctx)
            self.assertEqual(command["args"], ["--entry", "verify_installed", "--port", "tty0", "--version", "1.2.3"])
            frame = invoke_script(str(root), "verify_installed", ctx, command=command)
            self.assertEqual(frame["status"], "SUCCESS")
            self.assertEqual(frame["data"]["argv"],
                             ["--entry", "verify_installed", "--port", "tty0", "--version", "1.2.3"])
            self.assertEqual(frame["data"]["env"], "dev-1")
            self.assertIn("commands", spec)
            self.assertEqual(spec["commands"]["verify_installed"]["file"], "adapter.py")

    def test_cli_rejects_output_over_the_bounded_frame_size(self):
        with tempfile.TemporaryDirectory() as root:
            script = Path(root) / "noisy.py"
            script.write_text(
                "import sys\n"
                "sys.stdout.write('x' * %d)\n" % (MAX_SCRIPT_STDOUT_BYTES + 1),
                encoding="utf-8",
            )
            frame = invoke_script(root, "noisy", self._context(), timeout_sec=3)
        self.assertEqual(frame["status"], "FAILED")
        self.assertEqual(frame["error_code"], "OUTPUT_TOO_LARGE")
        self.assertTrue(frame["nonce"])

    def test_cli_bounds_stderr_and_requires_one_json_object(self):
        with tempfile.TemporaryDirectory() as root:
            script = Path(root) / "noisy.py"
            script.write_text(
                "import sys\n"
                "print('[]')\n"
                "sys.stderr.write('x' * %d)\n" % (MAX_SCRIPT_STDERR_BYTES + 1),
                encoding="utf-8",
            )
            oversized = invoke_script(root, "noisy", self._context(), timeout_sec=3)
            script.write_text("print('[]')\n", encoding="utf-8")
            scalar = invoke_script(root, "noisy", self._context(), timeout_sec=3)
        self.assertEqual(oversized["error_code"], "OUTPUT_TOO_LARGE")
        self.assertEqual(scalar["error_code"], "INVALID_JSON")

    def test_cli_rejects_an_oversized_json_input_before_starting(self):
        with tempfile.TemporaryDirectory() as root:
            script = Path(root) / "must-not-run.py"
            script.write_text("raise SystemExit(9)\n", encoding="utf-8")
            frame = invoke_script(root, "must-not-run",
                                  {"task_id": "task-1", "blob": "x" * MAX_SCRIPT_INPUT_BYTES})
        self.assertEqual(frame["error_code"], "INPUT_TOO_LARGE")

    def test_unresolved_variable_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            script = root / "adapter.py"
            script.write_text("print('{}')\n", encoding="utf-8")
            spec = resolve(str(root), metadata=self._metadata(script))
            with self.assertRaises(ValueError):
                resolve_command(spec, "verify_installed",
                                {**self._context(), "parameters": {}})

    def test_command_shape_is_validated(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            script = root / "adapter.py"
            script.write_text("print('{}')\n", encoding="utf-8")
            meta = self._metadata(script)
            meta["commands"]["verify_installed"]["args"] = ["ok", 1]
            with self.assertRaises(ValueError):
                resolve(str(root), metadata=meta)


if __name__ == "__main__":
    unittest.main()
