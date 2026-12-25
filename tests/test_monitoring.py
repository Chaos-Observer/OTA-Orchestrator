import unittest
from unittest.mock import patch

from ota.daemon import Daemon
from ota.monitoring import inventory, probe, report
from tests import test_operations


class Monitoring(unittest.TestCase):
    def setUp(self):
        env = test_operations.Operations()
        self.addCleanup(env.doCleanups)
        env.setUp()
        self.env = env
        self.fw = env.fw
        self.inst = env.inst
        self.iid = self.inst.instance_id
        self.inst.monitoring = {"mode": "hybrid", "stale_after_sec": 90}
        self.inst.targets = [{"id": "a", "resources": ["bus"]},
                             {"id": "b", "parameters": {"demo_online": False}},
                             {"id": "c", "enabled": False}]
        self.fw.register_instance(self.inst)
        self.now = 1000
        self.fw.clock = lambda: self.now

    def test_daemon_polls_real_program_without_creating_run(self):
        d = Daemon(self.fw)
        for online in (True, False):
            result = d.step()["probe"]
            self.assertEqual(result["result"], "ok")
            self.assertIs(result["online"], online)
        self.assertIsNone(d.step()["probe"])
        self.assertEqual([r["activity"] for r in inventory(self.fw)], ["online", "offline", "unknown"])
        self.assertFalse(self.fw.store.list_runs())
        self.assertFalse(inventory(self.fw)[2]["can_probe"])
        with self.assertRaises(ValueError):
            probe(self.fw, self.iid, "c")
        self.now += 30
        self.assertEqual(d.step()["probe"]["device_id"], "a")

    def test_failed_probe_preserves_version_and_ages_out_across_restart(self):
        self.assertEqual(probe(self.fw, self.iid, "a")["result"], "ok")
        self.now += 5
        with patch("ota.monitoring.invoke_script", return_value={"error_code": "timeout"}):
            failed = probe(self.fw, self.iid, "a")
            self.assertEqual(failed["result"], "failed")
            self.assertNotIn("online", failed)
        state = inventory(self.fw)[0]
        self.assertEqual(state["last_seen_at"], 1000)
        self.assertEqual(state["last_probe_at"], 1005)
        self.assertEqual(state["probe_error"], "timeout")
        self.assertEqual(state["activity"], "online")
        self.fw.close()
        self.env.open()
        self.env.fw.clock = lambda: 1090
        row = inventory(self.env.fw)[0]
        self.assertEqual(row["activity"], "stale")
        self.assertNotIn("upgrade_allowed", row)
        self.assertEqual(row["current_version"], "1.0.0")

    def test_out_of_order_reports_and_changed_target(self):
        report(self.fw, self.iid, "a", {"online": True}, 990)
        report(self.fw, self.iid, "a", {"online": False}, 999)
        for stamp in (998, 999, 1001):
            with self.assertRaises(ValueError):
                report(self.fw, self.iid, "a", {"online": True}, stamp)
        self.assertEqual(inventory(self.fw)[0]["last_seen_at"], 990)
        self.assertEqual(inventory(self.fw)[0]["activity"], "offline")
        self.inst.targets[0]["parameters"] = {"address": 123}
        self.fw.register_instance(self.inst)
        self.assertEqual(inventory(self.fw)[0]["activity"], "unknown")

    def test_lease_and_late_probe_during_push(self):
        from copy import deepcopy
        other = deepcopy(self.inst)
        other.instance_id = "peer"
        other.targets = [{"id": "x", "resources": ["bus"]}]
        self.fw.register_instance(other)
        run = self.fw.create_run("peer", "ops", "2.0.0")
        peer = test_operations.make_framework(state_root=str(self.env.path))
        self.addCleanup(peer.close)
        peer.clock = self.fw.clock

        def incoming(*args):
            self.assertFalse(peer.claim_task(run.run_id, run.tasks[0].task_id, "worker"))
            self.assertEqual(probe(peer, self.iid, "a")["result"], "busy")
            report(peer, self.iid, "a", {"online": False})
            return {"online": True}

        with patch("ota.monitoring._run_probe", side_effect=incoming):
            result = probe(self.fw, self.iid, "a")
            self.assertEqual(result["result"], "changed")
            self.assertNotIn("online", result)
        self.assertEqual(inventory(self.fw, self.iid)[0]["activity"], "offline")
        self.assertTrue(peer.claim_task(run.run_id, run.tasks[0].task_id, "worker"))
        self.assertEqual(probe(self.fw, self.iid, "a")["result"], "busy")

    def test_parallel_polling_bound_and_claim_release(self):
        from threading import Barrier
        self.inst.monitoring.update(batch_size=2, concurrency=2)
        self.fw.register_instance(self.inst)
        barrier = Barrier(2)

        def observe(*args):
            barrier.wait(timeout=4)
            return {"online": True}

        with patch("ota.monitoring._run_probe", side_effect=observe):
            result = Daemon(self.fw).step()["probe"]
        self.assertEqual(result["count"], 2)
        self.assertEqual(self.fw.store.busy_resources(self.now), {})
        self.assertIsNone(Daemon(self.fw).step()["probe"])

    def test_version_comparison_requires_matching_version_domains(self):
        report(self.fw, self.iid, "a", dict(online=True, current_version="vendor-119",
                                          version_comparable=False), 990)
        row = inventory(self.fw)[0]
        self.assertEqual(row["current_version"], "vendor-119")
        self.assertIsNone(row["version_matches"])
        report(self.fw, self.iid, "a", dict(online=True), 991)
        self.assertIsNone(inventory(self.fw)[0]["version_matches"])
        report(self.fw, self.iid, "a", dict(online=True, current_version=row["target_version"]), 992)
        self.assertIs(inventory(self.fw)[0]["version_matches"], True)
        for bad in (dict(version_comparable=False), dict(version_comparable=1, current_version="1")):
            with self.assertRaises(ValueError):
                report(self.fw, self.iid, "a", dict(online=True, **bad), 993)

    def test_mode_gate_and_invalid_frames(self):
        with self.assertRaises(ValueError):
            report(self.fw, self.iid, "a", {"online": "true"})
        self.inst.monitoring = {}
        self.fw.register_instance(self.inst)
        self.assertIsNone(Daemon(self.fw).step()["probe"])
        with self.assertRaises(ValueError):
            report(self.fw, self.iid, "a", {"online": True})
        with self.assertRaises(ValueError):
            probe(self.fw, self.iid, "a")
        self.inst.monitoring = {"mode": "manual", "interval_sec": 0}
        with self.assertRaises(ValueError):
            self.fw.register_instance(self.inst)
