import shutil
import tempfile
import unittest
from pathlib import Path

from ota.cli import make_framework
from ota.executor import Executor
from ota.operations import request_control
from ota.rules import load_archive, load_instance
from ota.script_selftest import selftest_script_dir


class Operations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.root = Path(__file__).resolve().parents[1]
        self.sd = self.path / "program"
        shutil.copytree(self.root / "examples/program-v2", self.sd)
        self.open()
        cfg = self.root / "config"
        self.inst = load_instance(str(cfg / "instances/robot-mcu-v2.yaml"))
        self.inst.device_selector.member_snapshot = ["test"]
        self.inst.script_ref.script_dir = str(self.sd)
        self.inst.script_ref.program = {"parameters": {"profile": "test"}}
        for v in ("1", "2"):
            self.fw.publish_archive(load_archive(str(cfg / ("manifests/mcu-%s.0.0.json" % v))))

    def open(self):
        self.fw = make_framework(state_root=str(self.path))
        self.addCleanup(self.fw.close)
        self.ex = Executor(self.fw)

    def start(self):
        self.fw.register_instance(self.inst)
        run = self.fw.create_run(self.inst.instance_id, "ops", "2.0.0")
        self.rid, self.tid = run.run_id, run.tasks[0].task_id
        self.ex.execute_ready()

    def task(self):
        return self.fw.get_run(self.rid).tasks[0]

    def control(self, action):
        request_control(self.fw, self.rid, self.tid, action, "test")
        self.ex.execute_ready()

    def test_restart_recovers_with_stable_id_and_context(self):
        self.start()
        s = self.task().execution
        self.assertEqual(s["phase"], "waiting")
        self.assertEqual(s["data"]["profile"], "test")
        self.fw.close()
        (self.sd / "script.yaml").write_text("workflow: {}", encoding="utf8")
        self.open()
        self.ex.execute_ready()
        task = self.task()
        self.assertEqual(task.state.value, "SUCCESS")
        self.assertEqual(task.execution["data"]["ticket"], s["id"])
        self.assertEqual(self.ex.execute_ready(), [])

    def test_target_parameters_survive_restart_and_filter(self):
        self.inst.targets = [
            {"id": "a", "parameters": {"profile": "west", "address": 12}},
            {"id": "b", "parameters": {"ip": "192.0.2.10"}},
            {"id": "c", "enabled": False}, {"id": "d"}]
        self.inst.device_selector.exclude_device_ids = ["d"]
        self.start()
        self.fw.close()
        self.open()
        tasks = self.fw.get_run(self.rid).tasks
        self.assertEqual([t.device_id for t in tasks], ["a", "b"])
        self.assertEqual([t.execution["data"]["profile"] for t in tasks], ["west", "test"])
        calls = self.trace(lambda ctx: None)
        self.ex.execute_ready()
        for ctx in calls:
            expected = {"profile": "west", "address": 12} if ctx["device_id"] == "a" else {
                "profile": "test", "ip": "192.0.2.10"}
            self.assertEqual(ctx["parameters"], expected)
        self.assertTrue(self.fw.get_run(self.rid).closed)

    def test_conflicting_targets_do_not_block_independent_bus(self):
        self.inst.targets = [{"id": "a", "resources": ["bus", "probe"]},
                             {"id": "b", "resources": ["bus"]},
                             {"id": "c", "resources": ["other"]}]
        self.inst.strategy.concurrency = 2
        self.start()
        tasks = self.fw.get_run(self.rid).tasks
        self.assertEqual([t.state.value for t in tasks], ["RUNNING", "PENDING", "RUNNING"])
        self.assertEqual(self.fw.dispatchable(self.rid), [])
        self.ex.execute_ready()
        self.assertEqual(self.fw.dispatchable(self.rid), [tasks[1].task_id])

    def test_resource_claim_across_instances_and_paused_restart(self):
        from copy import deepcopy
        self.inst.targets = [{"id": "a", "resources": ["bus-A"]}]
        other = deepcopy(self.inst)
        other.instance_id = "second"
        other.targets = [{"id": "b", "resources": ["bus-A"]}]
        self.fw.register_instance(self.inst)
        self.fw.register_instance(other)
        first = self.fw.create_run(self.inst.instance_id, "ops", "2.0.0")
        second = self.fw.create_run(other.instance_id, "ops", "2.0.0")
        self.rid, self.tid = first.run_id, first.tasks[0].task_id
        second_id = second.tasks[0].task_id
        peer = make_framework(state_root=str(self.path))
        self.addCleanup(peer.close)
        self.assertEqual(peer.dispatchable(second.run_id), [second_id])
        self.assertTrue(self.fw.claim_task(self.rid, self.tid, "first"))
        self.assertFalse(peer.claim_task(second.run_id, second_id, "second"))
        self.fw.release_task(self.rid, self.tid, "first")
        self.ex.execute_ready(self.rid)
        self.control("pause")
        self.fw.close()
        self.open()
        self.assertFalse(peer.dispatchable(second.run_id))
        self.assertFalse(peer.claim_task(second.run_id, second_id, "second"))
        request_control(self.fw, self.rid, self.tid, "cancel", "ops")
        self.ex.execute_ready(self.rid)
        self.assertTrue(peer.claim_task(second.run_id, second_id, "second"))

    def test_target_validation_and_rollback_address_drift(self):
        for rows in ([{"id": "x"}, {"id": "x"}], [{"id": "x", "parameters": []}],
                     [{"id": "x", "resources": "bus"}], [{"id": "x", "enabled": "no"}]):
            self.inst.targets = rows
            with self.assertRaises(ValueError):
                self.fw.register_instance(self.inst)
        self.inst.targets = [{"id": "a", "parameters": {"address": 1}}]
        self.start()
        self.control("cancel")
        self.inst.targets[0]["parameters"]["address"] = 2
        self.fw.register_instance(self.inst)
        with self.assertRaisesRegex(ValueError, "寻址参数"):
            self.fw.confirm_rollback(self.rid, "ops")

    def test_target_yaml_local_and_bundle_redaction(self):
        import tarfile
        import yaml
        from ota.bundle import create_bundle
        cfg = shutil.copytree(self.root / "config", self.path / "config")
        source = cfg / "instances/robot-mcu-v2.yaml"
        doc = yaml.safe_load(source.read_text(encoding="utf8"))
        doc.pop("member_snapshot")
        doc["script_ref"]["script_dir"] = str(self.sd)
        source.write_text(yaml.safe_dump(doc), encoding="utf8")
        local = load_instance(str(source))
        self.assertEqual(local.device_selector.member_snapshot, [])
        self.assertEqual(local.targets, [])
        doc["local_execution"] = True
        source.write_text(yaml.safe_dump(doc), encoding="utf8")
        local = load_instance(str(source))
        self.assertEqual(local.device_selector.member_snapshot, [local.instance_id + "-local"])
        doc["targets"] = [{"id": "test", "parameters": {"ip": "192.0.2.15"}}]
        source.write_text(yaml.safe_dump(doc), encoding="utf8")
        for include in (False, True):
            package = self.path / ("example%s.tar.gz" % include)
            create_bundle(local.instance_id, str(cfg), str(package), with_members=include)
            with tarfile.open(package) as stream:
                data = yaml.safe_load(stream.extractfile("payload/config/instances/" + source.name))
            self.assertEqual(data.get("targets"), doc["targets"] if include else None)
            if not include:
                self.assertEqual(data["member_snapshot"]["device_ids"], [])

    def test_resource_hold_survives_restart_until_manual_resolution(self):
        from ota.recovery import reconcile
        from ota.monitoring import probe
        from copy import deepcopy
        self.inst.targets = [{"id": "a", "resources": ["fixture"]}]
        self.inst.monitoring = {"mode": "manual"}
        self.start()
        op = self.task().execution["id"]
        original = (self.sd / "demo.py").read_bytes()
        (self.sd / "demo.py").write_bytes(b"raise SystemExit(7)")
        self.ex.execute_ready()
        (self.sd / "demo.py").write_bytes(original)
        self.fw.close()
        self.open()
        self.assertTrue(self.fw.get_run(self.rid).closed)
        self.assertEqual(self.fw.store.holds()[0]["operation_id"], op)
        self.assertEqual(probe(self.fw, self.inst.instance_id, "a")["result"], "busy")
        other = deepcopy(self.inst)
        other.instance_id = "peer"
        other.targets[0]["id"] = "b"
        self.fw.register_instance(other)
        peer = self.fw.create_run("peer", "ops", "2.0.0")
        self.assertFalse(self.fw.dispatchable(peer.run_id))
        with self.assertRaises(ValueError):
            self.fw.confirm_rollback(self.rid, "ops")
        args = (self.fw, self.rid, self.tid, op, "ops")
        self.assertEqual(reconcile(*args, "query")["status"], "SUCCESS")
        self.assertTrue(self.fw.store.holds())
        with self.assertRaises(ValueError):
            reconcile(*args, "stopped")
        with self.assertRaises(ValueError):
            reconcile(*args, "success", "checked", "1.1")
        reconcile(*args, "success", "checked", "2.0.0")
        self.assertTrue(self.fw.dispatchable(peer.run_id))
        self.assertTrue(self.task().confirmed)
        self.assertFalse(self.fw.store.holds())
        with self.assertRaises(ValueError):
            reconcile(*args, "stopped", "duplicate")

    def test_nested_dependency_bundle_preserves_local_changes(self):
        import yaml
        from ota.bundle import create_bundle, import_bundle
        cfg = shutil.copytree(self.root / "config", self.path / "config")
        src = cfg / "instances/robot-mcu-v2.yaml"
        doc = yaml.safe_load(src.read_text(encoding="utf8"))
        doc["script_ref"]["script_dir"] = str(self.sd)
        src.write_text(yaml.safe_dump(doc), encoding="utf8")
        manifest = self.sd / "script.yaml"
        manifest.write_text(manifest.read_text(encoding="utf8") +
                            "\ndependencies: [lib/board/data.json]\n", encoding="utf8")
        dep = self.sd / "lib/board/data.json"
        dep.parent.mkdir(parents=True)
        dep.write_bytes(b'{"value": 12}')
        archive = str(self.path / "sample.tar.gz")
        create_bundle(self.inst.instance_id, str(cfg), archive)
        dest = self.path / "landing"
        scripts = self.path / "scripts"
        import_bundle(archive, str(dest), str(scripts))
        target = scripts / self.inst.script_ref.script_set_id / self.inst.script_ref.script_version / "lib/board/data.json"
        self.assertEqual(target.read_bytes(), dep.read_bytes())
        target.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "文件冲突"):
            import_bundle(archive, str(self.path / "second"), str(scripts))
        self.assertEqual(target.read_bytes(), b"changed")

    def test_dependency_change_blocks_invocation(self):
        path = self.sd / "script.yaml"
        path.write_text(path.read_text(encoding="utf8") + "\ndependencies: [lib/helper.py]\n", encoding="utf8")
        helper = self.sd / "lib/helper.py"
        helper.parent.mkdir()
        helper.write_bytes(b"VERSION=1")
        self.start()
        helper.write_bytes(b"VERSION=2")
        calls = self.trace(lambda ctx: None)
        self.ex.execute_ready()
        self.assertEqual(calls, [])
        self.assertEqual(self.task().state.value, "WAIT_CONFIRM")
        self.assertTrue(self.fw.store.holds())

    def test_schema_validation_precedes_dispatch(self):
        self.inst.targets = [{"id": "x"}, {"id": "y", "parameters": {"demo_online": 1}}]
        with self.assertRaisesRegex(ValueError, "y .*demo_online"):
            self.start()
        self.assertFalse(self.fw.store.list_runs())
        self.inst.targets[1]["parameters"] = {"demo_online": False, "other": [1, 2]}
        self.start()
        self.assertEqual(self.task().state.value, "RUNNING")

    def test_numeric_task_order_for_large_wave(self):
        self.inst.targets = [{"id": str(i)} for i in range(12)]
        self.fw.register_instance(self.inst)
        r = self.fw.create_run(self.inst.instance_id, "ops", "2.0.0")
        self.assertEqual([t.device_id for t in self.fw.get_run(r.run_id).tasks], [str(i) for i in range(12)])

    def test_pause_resume(self):
        self.start()
        op = self.task().execution["id"]
        self.control("pause")
        self.assertEqual(self.task().execution["phase"], "paused")
        self.assertFalse(self.ex.execute_ready())
        self.control("resume")
        self.assertEqual(self.task().execution["id"], op)
        self.control("query")
        self.assertEqual(self.task().state.value, "SUCCESS")

    def test_cancel_needs_program_ack(self):
        self.start()
        request_control(self.fw, self.rid, self.tid, "cancel", "ops")
        self.assertEqual(self.task().state.value, "RUNNING")
        self.ex.execute_ready()
        self.assertEqual(self.task().state.value, "CANCELLED")
        self.assertEqual(self.fw.store.load_instance(self.inst.instance_id).target_version_ptr.version, "1.0.0")

    def test_abort_calls_cancel(self):
        self.start()
        self.fw.abort_run(self.rid, "ops")
        self.ex.execute_ready()
        self.assertEqual(self.task().state.value, "CANCELLED")
        self.assertTrue(self.fw.get_run(self.rid).closed)

    def test_changed_program_not_executed(self):
        self.start()
        (self.sd / "demo.py").write_text("raise SystemExit(8)", encoding="utf8")
        self.ex.execute_ready()
        self.assertEqual(self.task().state.value, "WAIT_CONFIRM")
        self.assertIn("摘要", self.task().log_ref)

    def test_crash_in_call_queries_instead_of_restarting(self):
        self.start()
        s = self.task().execution
        s.update(phase="calling", next=0)
        self.fw.store.update_task_fields(self.tid, {"execution": s, "lease_until": 0})
        self.ex.execute_ready()
        self.assertEqual(self.task().state.value, "SUCCESS")
        self.assertEqual(self.task().execution["data"]["ticket"], s["id"])

    def test_unused_entries_do_not_require_programs(self):
        self.inst.script_ref.program.update(
            workflow={"switch": ["prepare"], "rollback": []},
            capabilities={"execute": "absent.exe"},
            controls=dict.fromkeys(("query", "pause", "resume", "cancel"), False))
        self.start()
        self.assertEqual(self.task().state.value, "SUCCESS")
        self.assertNotIn("execute", self.fw.get_run(self.rid).program_snapshot["files"])

    def test_query_limit_never_replays_execute(self):
        self.inst.script_ref.program["policy"] = {"max_queries": 1}
        self.start()
        self.task()
        calls = []

        def unresolved(directory, entry, ctx, timeout):
            calls.append(ctx["action"])
            return {"task_id": ctx["task_id"], "operation_id": "wrong",
                    "protocol_version": "2.0", "status": "SUCCESS"}

        self.ex.runner.run = unresolved
        self.ex.execute_ready()
        self.ex.execute_ready()
        self.assertEqual(calls, ["query"])
        self.assertEqual(self.task().state.value, "WAIT_CONFIRM")
        self.assertTrue(self.task().execution["uncertain"])

    def test_cancelled_run_without_rollback_has_no_auto_recovery(self):
        self.inst.script_ref.program["workflow"] = {"rollback": []}
        self.inst.strategy.rollback_mode = "auto"
        self.start()
        self.control("cancel")
        self.assertEqual(len(self.fw.store.list_runs()), 1)
        with self.assertRaises(ValueError):
            self.fw.confirm_rollback(self.rid, "ops")

    def trace(self, respond):
        calls = []
        original = self.ex.runner.run

        def run(directory, entry, ctx, timeout):
            calls.append(ctx)
            response = respond(ctx)
            if response is None:
                return original(directory, entry, ctx, timeout)
            from datetime import datetime, timezone
            from uuid import uuid4
            return dict(task_id=ctx["task_id"], operation_id=ctx["operation_id"],
                        protocol_version="2.0", timestamp=datetime.now(timezone.utc).isoformat(),
                        nonce=uuid4().hex, status=response)

        self.ex.runner.run = run
        return calls

    def test_control_errors_reconcile_without_replay(self):
        self.start()
        op = self.task().execution["id"]
        responses = iter(["RETRYING", "FAILED", "REJECTED", "SUCCESS", "RETRYING"])
        calls = self.trace(lambda ctx: next(responses, None))
        for action in ("pause", "cancel", "pause", "cancel", "query"):
            self.control(action)
            self.assertEqual(self.task().execution["phase"], "waiting")
            self.assertTrue(self.task().execution["uncertain"])
            self.assertEqual(self.task().attempts, 0)
        self.ex.execute_ready()
        self.assertEqual(self.task().state.value, "SUCCESS")
        self.assertEqual([c["action"] for c in calls],
                         ["pause", "cancel", "pause", "cancel", "query", "query", "verify", "finalize"])
        self.assertTrue(all(c["operation_id"] == op for c in calls[:6]))

    def test_stale_operator_and_late_executor_cannot_change_task(self):
        self.start()
        with self.assertRaisesRegex(ValueError, "操作编号"):
            request_control(self.fw, self.rid, self.tid, "cancel", "ops", "old")
        self.assertFalse(self.task().execution.get("request"))

        def takeover(ctx):
            self.fw.store.update_task_fields(self.tid, {"lease_until": 0})
            self.assertTrue(self.fw.claim_task(self.rid, self.tid, "new", polling=True))
            return "CANCELLED"

        calls = self.trace(takeover)
        self.assertEqual(self.ex.execute_ready()[0]["result"], "STOPPED")
        self.assertEqual(self.task().claimed_by, "new")
        self.assertEqual(self.task().state.value, "RUNNING")
        self.assertEqual(len(calls), 1)

    def test_aborted_pause_without_cancel_is_bounded(self):
        self.inst.script_ref.program.update(controls={"cancel": False, "resume": False},
                                           policy={"max_queries": 1})
        self.start()
        self.control("pause")
        self.assertFalse(self.ex.execute_ready())
        self.fw.abort_run(self.rid, "ops")
        calls = self.trace(lambda ctx: "PAUSED")
        self.ex.execute_ready()
        self.ex.execute_ready()
        self.assertEqual([c["action"] for c in calls], ["query"])
        self.assertEqual(self.task().state.value, "WAIT_CONFIRM")
        self.assertTrue(self.fw.get_run(self.rid).closed)

    def test_cancel_with_auto_rollback_never_restarts_device(self):
        self.inst.strategy.rollback_mode = "auto"
        self.start()
        self.control("cancel")
        self.assertEqual(len(self.fw.store.list_runs()), 1)
        self.assertFalse(self.ex.execute_ready())

    def test_rejected_device_does_not_receive_automatic_rollback(self):
        self.inst.strategy.rollback_mode = "auto"
        self.trace(lambda ctx: "REJECTED" if ctx["action"] == "prepare" else None)
        self.start()
        self.assertEqual(self.task().state.value, "REJECTED")
        self.assertEqual(len(self.fw.store.list_runs()), 1)

    def test_restart_during_finalize_uses_saved_failure(self):
        self.start()

        def crash(ctx):
            if ctx["action"] == "finalize":
                raise SystemExit(9)
            return "FAILED" if ctx["action"] == "query" else None

        calls = self.trace(crash)
        with self.assertRaises(SystemExit):
            self.ex.execute_ready()
        self.assertEqual([c["action"] for c in calls], ["query", "on_failure", "finalize"])
        self.fw.close()
        self.open()
        resumed = self.trace(lambda ctx: None)
        self.ex.execute_ready()
        self.assertEqual([c["action"] for c in resumed], ["finalize"])
        self.assertEqual(resumed[0]["context"]["outcome"]["status"], "FAILED")
        self.assertEqual(self.task().state.value, "WAIT_CONFIRM")

    def test_primary_retry_budget_and_failure_hooks(self):
        self.inst.strategy.retry_count = 1
        calls = self.trace(lambda ctx: "RETRYING" if ctx["action"] == "execute" else None)
        self.start()
        self.assertEqual(self.task().state.value, "RETRYING")
        self.fw.store.update_task_fields(self.tid, {"updated_at": 0})
        self.assertEqual(self.fw.tick(), [])
        self.ex.execute_ready()
        self.assertEqual([c["action"] for c in calls],
                         ["prepare", "execute", "execute", "on_failure", "finalize"])
        self.assertEqual(calls[1]["operation_id"], calls[2]["operation_id"])
        self.assertEqual(calls[-1]["context"]["outcome"]["error_code"], "RETRY_EXHAUSTED:RETRY")
        self.assertEqual(self.task().state.value, "WAIT_CONFIRM")

    def test_abort_during_primary_retry_does_not_strand_task(self):
        def abort(ctx):
            if ctx["action"] == "execute":
                self.fw.abort_run(self.rid, "ops")
                return "RETRYING"

        calls = self.trace(abort)
        self.start()
        self.assertTrue(self.fw.get_run(self.rid).closed)
        self.assertEqual(self.task().state.value, "CANCELLED")
        self.assertEqual([c["action"] for c in calls], ["prepare", "execute", "finalize"])

    def test_selftest_checks_each_shared_action_and_final_step(self):
        import yaml
        manifest = self.sd / "script.yaml"
        spec = yaml.safe_load(manifest.read_text(encoding="utf8"))
        spec["controls"]["pause"] = "query"
        manifest.write_text(yaml.safe_dump(spec), encoding="utf8")
        path = self.sd / "demo.py"
        path.write_text(path.read_text(encoding="utf8").replace(
            'response.update(status="PAUSED")', 'response.update(status="SUCCESS")'
        ).replace('{"passed": True}', '{"passed": False}'), encoding="utf8")
        result = selftest_script_dir(str(self.sd))
        self.assertFalse(result["ok"])
        self.assertTrue(result["entries"]["query"]["raw_ok"])
        self.assertFalse(result["entries"]["pause"]["raw_ok"])
        self.assertFalse(result["entries"]["switch/3/verify"]["raw_ok"])
        self.assertFalse(result["entries"]["rollback/2/verify"]["raw_ok"])

    def test_selftest_and_rejection_before_execution(self):
        result = selftest_script_dir(str(self.sd))
        self.assertTrue(result["ok"], result["errors"])
        self.inst.script_ref.program["workflow"] = {"switch": ["missing"]}
        with self.assertRaises(ValueError):
            self.start()
        self.assertFalse(self.fw.store.list_runs())
