"""Release review checks. Run from a source checkout with Python 3.9+.

Each check expresses the desired behavior. Failures are expected on the
reviewed 2.15.0 baseline. All workspaces and user data are temporary.
"""
import os
import sys
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from ota import Executor, Rollout, Workspace
from ota.campaign import campaigns, submit
from ota.operations import Operation
from ota.recovery import reconcile
from ota.rules import load_archive
from ota.sync import CascadeRuntime
from ota_web import sim_registry
import test_operations
import test_workspace


class ReleaseReview(unittest.TestCase):
    def site(self, fail=False):
        case = test_workspace.WorkspaceTests()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.install(fail)
        return case

    def test_historical_failure_cannot_roll_back_a_newer_success(self):
        site = self.site(fail=True)
        with site.ws.framework() as fw:
            inst = fw.store.load_instance("fleet-01")
            # Give the mock a rollback entry. The test only attempts admission.
            inst.script_ref.program["workflow"] = {"rollback": ["upgrade"]}
            fw.register_instance(inst)
            first = fw.create_run("fleet-01", "ops", "2.0.0")
            Executor(fw).execute_ready()
            self.assertEqual(fw.get_run(first.run_id).status.value, "DEGRADED")
            fw.create_run("fleet-01", "ops", "3.0.0")
            Executor(fw).execute_ready()
            self.assertEqual(fw.store.load_instance("fleet-01").target_version_ptr.version, "3.0.0")
            try:
                fw.confirm_rollback(first.run_id, "ops")
            except ValueError:
                pass
            self.assertEqual(len(fw.store.list_runs()), 2, "旧失败单创建了第三张切换单")

    @patch.dict(os.environ, EDGE_TEST="local-test")
    def test_receipt_created_after_backup_does_not_block_sync(self):
        site = self.site()
        parent = Workspace.init(site.root / "line", "line", 2)
        site.link(parent, site.ws, "EDGE_TEST")
        site.ws.allowed.append("fleet-01")
        parent.backup(site.root / "snapshot")
        with site.ws.framework() as edge:
            with parent.framework() as line, CascadeRuntime(line) as listener:
                submit(line, ["edge"], "fleet-01", "2.0.0", uid="after-backup")
                site.connect(listener, edge).step()
                Executor(edge).execute_ready()
                self.assertEqual(campaigns(edge)[0]["status"], "SUCCESS")
            copy = Workspace.restore(site.root / "snapshot", site.root / "restored")
            site.link(copy, site.ws, "EDGE_TEST")
            with copy.framework() as line, CascadeRuntime(line) as listener:
                client = site.connect(listener, edge)
                submit(line, ["edge"], "fleet-01", "3.0.0", uid="next")
                errors = []
                for _ in range(3):
                    try:
                        client.step()
                    except ValueError as exc:
                        errors.append(str(exc))
                self.assertTrue(campaigns(edge, "next"), errors)
                self.assertEqual(len(campaigns(edge, "after-backup")), 1)
                self.assertEqual(copy.inspect(line)["children"][0]["health"], "ONLINE")

    def test_invalid_rollouts_rejected_before_dispatch(self):
        site = self.site()
        with site.ws.framework() as fw:
            for policy in (Rollout(mode="stage", batch_size=1),
                           Rollout(mode="staged", batch_size=-1),
                           Rollout(mode="canary", canary_count=1, abort_threshold=2)):
                with self.subTest(policy=policy), self.assertRaises(ValueError):
                    fw.preview_run("fleet-01", "2.0.0", policy)

    def test_manual_query_has_the_original_runtime_directories(self):
        case = test_operations.Operations()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.fw.close()
        workspace = Workspace.init(case.path / "ws", "edge", 2)
        with workspace.framework() as fw:
            case.fw = fw
            case.ex = Executor(fw)
            for version in ("1.0.0", "2.0.0"):
                path = case.root / "config" / "manifests" / ("mcu-%s.json" % version)
                fw.publish_archive(load_archive(str(path)))
            original = Operation._invoke
            calls = []

            def capture(operation, action, *args):
                calls.append((action, operation.base.get("runtime", {})))
                return original(operation, action, *args)

            with patch.object(Operation, "_invoke", capture):
                case.start()
                op = case.task().execution["id"]
                file = case.sd / "demo.py"
                data = file.read_bytes()
                file.write_bytes(data + b"\n")
                case.ex.execute_ready()
                file.write_bytes(data)
                self.assertEqual(len(fw.store.holds()), 1)
                reconcile(fw, case.rid, case.tid, op, "ops", "query")
            self.assertEqual(calls[-1][0], "query")
            self.assertIn("checkpoint_dir", calls[0][1])
            self.assertEqual(calls[-1][1], calls[0][1])

    def test_mixed_receipts_survive_restart_and_replay(self):
        from ota.campaign import exchange
        site = self.site()
        site.ws.children.update(a={"level": 4}, b={"level": 4})
        def success(uid):
            return dict(id=uid, status="SUCCESS", done=True, run_id="r-" + uid, message="")
        with site.ws.framework() as fw:
            for node in ("a", "b"):
                submit(fw, [node], "fleet-01", "2.0.0", uid=node)
            updates = [success("missing"), success("b"), success("a")]
            exchange(fw, "a", updates)
            count = fw.audit.total_events()
            exchange(fw, "a", updates)
            self.assertEqual(count, fw.audit.total_events())
        with site.ws.framework() as fw:
            self.assertEqual(campaigns(fw, "a")[0]["status"], "SUCCESS")
            self.assertEqual(campaigns(fw, "b")[0]["status"], "QUEUED")
            view = site.ws.inspect(fw)
            self.assertEqual(view["unmatched_count"], 2)
            self.assertEqual({(r["child"], r["id"]) for r in view["unmatched"]},
                             {("a", "b"), ("a", "missing")})
            with self.assertRaises(ValueError):
                submit(fw, ["a"], "fleet-01", "3.0.0", uid="missing")

    def test_simulation_releases_only_its_own_resources_on_error(self):
        from sim.multi import base
        from sim.scenario import SimScenario
        from sim.sandbox import isolated
        created = []
        def fail():
            created.append(Path(SimScenario("inside").root))
            created.append(Path(base()[2]))
            raise ValueError("scenario failed")
        with isolated(), patch.dict(sim_registry.SCENARIOS, failure=(fail, "failure", 0)):
            outside = SimScenario("outside")
            with self.assertRaisesRegex(ValueError, "scenario failed"):
                sim_registry.run_scenario("failure")
            self.assertTrue(all(not path.exists() for path in created))
            self.assertEqual(outside.fw.store.list_runs(), [])

    def test_bad_rollout_never_locks_instance(self):
        site = self.site()
        with site.ws.framework() as fw:
            for policy in (Rollout(mode="unknown"), Rollout(batch_size=True),
                           Rollout(canary_count=-1), Rollout(abort_threshold=float("nan"))):
                with self.assertRaises(ValueError):
                    fw.create_run("fleet-01", "ops", "2.0.0", rollout=policy)
            self.assertFalse(fw.store.list_runs())
            self.assertIsNone(fw.store.load_instance("fleet-01").locked_by)

    def test_simulation_preserves_other_temporary_directories(self):
        site = self.site()
        sibling = site.root / "multi_unrelated"

        def example():
            sibling.mkdir()
            return {}

        # Limit the simulator's view to this test's private temporary root.
        with patch.object(tempfile, "gettempdir", return_value=str(site.root)), \
                patch.dict(sim_registry.SCENARIOS, review=(example, "review", 0)):
            sim_registry.run_scenario("review")
        self.assertTrue(sibling.is_dir(), "清理器删除了未登记的目录")


if __name__ == "__main__":
    unittest.main(verbosity=2)
