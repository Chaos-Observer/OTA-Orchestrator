"""Exercise the public JSON protocol with real child processes."""
import json
import tempfile
import unittest
from pathlib import Path

from ota.cli import make_framework
from ota.executor import Executor
from ota.rules import load_archive, load_instance, load_rule_template
from ota.script_selftest import selftest_script_dir
from ota.script_contract import validate_script_dir


PROGRAM = """
import json, sys, uuid
from datetime import datetime, timezone
ctx = json.load(sys.stdin)
assert ctx['parameters']['x'] == '\\u4e2d'
if ctx['step'] > 1:
    assert ctx['last_accepted_ts']
print(json.dumps(dict(task_id=ctx['task_id'], status='SUCCESS',
    timestamp=datetime.now(timezone.utc).isoformat(), nonce=uuid.uuid4().hex,
    current_version=ctx['target_version']['version'], self_accept_result={'passed': True})))
"""


class Programs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.fw = make_framework(state_root=tmp.name)
        self.addCleanup(self.fw.close)
        config = Path(__file__).resolve().parents[1] / "config"
        self.rules = load_rule_template(str(config / "rules.schema.yaml"))
        inst = load_instance(str(config / "instances/robot-mcu-v2.yaml"))
        inst.device_selector.member_snapshot = ["D"]
        self.fw.register_instance(inst)
        self.fw.publish_archive(load_archive(str(config / "manifests/mcu-2.0.0.json")))
        self.run_id = self.fw.create_run(inst.instance_id, "ops", "2.0.0").run_id
        self.meta = dict(script_set_id="custom", script_version="1", script_hash="test",
                         files={}, workflow={"switch": ["update"]}, parameters={"x": "中"})
        self.program = self.path / "update.py"
        self.program.write_text(PROGRAM, encoding="utf8")

    def save(self):
        (self.path / "script.yaml").write_text(json.dumps(self.meta), encoding="utf8")

    def execute(self):
        Executor(self.fw, str(self.path), rules=self.rules).execute_ready(self.run_id)
        return self.fw.get_run(self.run_id).tasks[0]

    def test_single_program(self):
        self.save()
        self.assertEqual(validate_script_dir(str(self.path), self.rules), [])
        self.assertTrue(selftest_script_dir(str(self.path), self.rules)["ok"])
        self.assertEqual(self.execute().state.value, "SUCCESS")

    def test_stages_share_accepted_timestamp(self):
        self.meta["workflow"]["switch"].append("complete.py")
        (self.path / "complete.py").write_text(PROGRAM, encoding="utf8")
        self.save()
        self.assertTrue(selftest_script_dir(str(self.path), self.rules)["ok"])
        task = self.execute()
        self.assertEqual((task.state.value, task.stage), ("SUCCESS", "complete.py"))

    def test_bad_frame_stops_sequence(self):
        self.meta["workflow"]["switch"].append("complete.py")
        marker = self.path / "called"
        (self.path / "complete.py").write_text("open(%r,'w').close()" % str(marker), encoding="utf8")
        self.program.write_text(PROGRAM.replace("ctx['task_id']", "'other'"), encoding="utf8")
        self.save()
        self.assertEqual(self.execute().state.value, "WAIT_CONFIRM")
        self.assertFalse(marker.exists())

    def test_bad_process_not_valid_selftest(self):
        self.program.write_text("raise SystemExit(7)", encoding="utf8")
        self.save()
        self.assertFalse(selftest_script_dir(str(self.path), self.rules)["ok"])
        self.assertEqual(self.execute().error_code, "SCRIPT_EXIT_7")

    def test_terminal_frame_requires_boolean(self):
        self.program.write_text(PROGRAM.replace("True", "'false'"), encoding="utf8")
        self.save()
        self.assertFalse(selftest_script_dir(str(self.path), self.rules)["ok"])
        self.assertEqual(self.execute().state.value, "WAIT_CONFIRM")
