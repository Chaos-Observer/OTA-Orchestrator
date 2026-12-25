import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ota.cascade_probe import accept_acks, accept_requests, accept_results, create, get, outgoing_results, pending_requests
from ota.runtime import make_framework


class Node:
    def __init__(self, node, level, parent=None, children=None):
        self.node, self.level = node, level
        self.children = children or {}
        self.upstream = {"id": parent} if parent else None
        self.stream_mode = ("bidirectional" if parent and self.children else
                            "upstream" if parent else "downstream" if self.children else "disabled")
        self.streams_configured = False
        self.probe_allowed = []
        self.home = Path(".")


def wait_for(test, fw, rid, predicate, timeout=3):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = get(fw, rid)
        if predicate(value):
            return value
        time.sleep(.01)
    test.fail("probe job did not reach expected state")


class CascadeProbeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fw = make_framework(1, "hq", state_root=str(Path(self.tmp.name) / "hq"))
        self.addCleanup(self.fw.close)

    def topology(self):
        self.fw.workspace = Node("hq", 1, children={"line": {"level": 2}})
        mid = make_framework(2, "line", state_root=str(Path(self.tmp.name) / "line"))
        leaf = make_framework(3, "edge", state_root=str(Path(self.tmp.name) / "edge"))
        mid.workspace = Node("line", 2, parent="hq", children={"edge": {"level": 3}})
        leaf.workspace = Node("edge", 3, parent="line")
        self.addCleanup(mid.close)
        self.addCleanup(leaf.close)
        return mid, leaf

    def test_asynchronous_local_snapshot_and_validation(self):
        with patch("ota.monitoring.inventory", return_value=[]):
            result = create(self.fw, "all", timeout_sec=5)
            self.assertIn(result["status"], ("pending", "complete"))
            done = wait_for(self, self.fw, result["request_id"], lambda x: x["status"] == "complete")
        self.assertEqual(done["tree"][0]["node_id"], "hq")
        self.assertEqual(done["summary"]["expected"], 0)
        self.assertEqual(pending_requests(self.fw, "unknown"), [])
        with self.assertRaises(ValueError):
            create(self.fw, {"levels": [0]})
        with self.assertRaises(ValueError):
            create(self.fw, "all", timeout_sec=121)
        with self.assertRaises(ValueError):
            get(self.fw, "../bad")

    def test_mock_cli_target_returns_the_exact_fresh_sample(self):
        import copy
        from tests.test_operations import Operations
        fixture = Operations()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        inst = copy.deepcopy(fixture.inst)
        inst.instance_id = "probe-mock"
        inst.monitoring = {"mode": "manual", "timeout_sec": 2, "stale_after_sec": 90}
        inst.targets = [{"id": "probe-target"}]
        inst.device_selector.member_snapshot = []
        self.fw.register_instance(inst)
        result = create(self.fw, {"instance_ids": [inst.instance_id],
                                  "device_ids": ["probe-target"]}, timeout_sec=5)
        done = wait_for(self, self.fw, result["request_id"],
                        lambda x: x["status"] in ("complete", "partial", "timeout"))
        device = done["tree"][0]["devices"][0]
        self.assertEqual(device["probe"]["result"], "ok")
        self.assertTrue(device["online"])
        self.assertEqual(device["current_version"], "1.0.0")
        self.assertEqual(device["target_version"], inst.target_version_ptr.version)
        self.assertTrue(device["version_matches"])
        self.assertFalse(self.fw.store.list_runs())

    def test_slow_device_work_never_runs_in_request_thread(self):
        import threading
        entered, release = threading.Event(), threading.Event()
        row = dict(instance_id="pack", device_id="d1", enabled=True, can_probe=True)
        def slow_probe(fw, iid, did, fallback="", **kwargs):
            entered.set()
            release.wait(2)
            return dict(device_id=did, result="failed", error="script deadline")
        from types import SimpleNamespace
        fake_instance = SimpleNamespace(target_version_ptr=SimpleNamespace(version="1"),
                                        monitoring={"timeout_sec": 2})
        with patch.object(self.fw.store, "load_instance", return_value=fake_instance), patch(
                "ota.monitoring.inventory", return_value=[row]), patch(
                "ota.monitoring.probe", side_effect=slow_probe):
            start = time.monotonic()
            job = create(self.fw, "all", timeout_sec=4)
            self.assertLess(time.monotonic() - start, .25)
            self.assertTrue(entered.wait(1))
            self.assertEqual(get(self.fw, job["request_id"])["status"], "pending")
            release.set()
            result = wait_for(self, self.fw, job["request_id"], lambda x: x["status"] == "partial")
        self.assertEqual(result["tree"][0]["devices"][0]["probe"]["error"], "script deadline")
        self.assertIsNone(result["tree"][0]["devices"][0]["online"])

    def test_three_level_partial_results_relay_idempotency_and_full_path(self):
        mid, leaf = self.topology()
        with patch("ota.monitoring.inventory", return_value=[]):
            root_job = create(self.fw, "all", timeout_sec=10)
            rid = root_job["request_id"]
            wait_for(self, self.fw, rid, lambda x: bool(x["tree"]))
            accept_requests(mid, pending_requests(self.fw, "line"), "hq")
            wait_for(self, mid, rid, lambda x: bool(x["tree"]))
            first = outgoing_results(mid)
            self.assertEqual(first[0]["records"][0]["record"]["node_id"], "line")
            ack = accept_results(self.fw, "line", first)
            before = get(self.fw, rid)
            self.assertEqual(ack, accept_results(self.fw, "line", first))
            self.assertEqual(get(self.fw, rid)["revision"], before["revision"])
            accept_acks(mid, "hq", ack)
            accept_requests(leaf, pending_requests(mid, "edge"), "line")
            wait_for(self, leaf, rid, lambda x: bool(x["tree"]))
            leaf_rows = outgoing_results(leaf)
            self.assertTrue(leaf_rows[0]["complete"])
            leaf_ack = accept_results(mid, "edge", leaf_rows)
            accept_acks(leaf, "line", leaf_ack)
            relayed = outgoing_results(mid)
            self.assertTrue(relayed[0]["complete"])
            final_ack = accept_results(self.fw, "line", relayed)
            accept_acks(mid, "hq", final_ack)
            final = get(self.fw, rid)
        self.assertEqual(final["status"], "complete")
        self.assertEqual([row["path"] for row in final["tree"]],
                         [["hq"], ["hq", "line"], ["hq", "line", "edge"]])
        self.assertEqual(final["pending_children"], [])

    def test_node_and_level_scope_keeps_deeper_branch(self):
        mid, leaf = self.topology()
        with patch("ota.monitoring.inventory", return_value=[]):
            job = create(self.fw, {"node_ids": ["edge"], "levels": [3]}, timeout_sec=10)
            rid = job["request_id"]
            wait_for(self, self.fw, rid, lambda x: bool(x["tree"]))
            import json
            self.assertEqual(json.loads(self.fw.store.conn.execute(
                "SELECT data FROM cascade_probe_records WHERE job=? ORDER BY seq LIMIT 1",
                (rid,)).fetchone()[0])["status"], "skipped")
            accept_requests(mid, pending_requests(self.fw, "line"), "hq")
            wait_for(self, mid, rid, lambda x: bool(x["tree"]))
            accept_acks(mid, "hq", accept_results(self.fw, "line", outgoing_results(mid)))
            accept_requests(leaf, pending_requests(mid, "edge"), "line")
            wait_for(self, leaf, rid, lambda x: bool(x["tree"]))
            accept_acks(leaf, "line", accept_results(mid, "edge", outgoing_results(leaf)))
            accept_acks(mid, "hq", accept_results(self.fw, "line", outgoing_results(mid)))
            result = get(self.fw, rid)
        self.assertEqual(result["status"], "complete")
        self.assertEqual([x["node_id"] for x in result["tree"]], ["hq", "line", "edge"])
        self.assertEqual(result["tree"][-1]["status"], "no_match")

    def test_remote_instance_policy_is_visible_and_filters_devices(self):
        from types import SimpleNamespace
        self.fw.workspace = Node("hq", 1, children={"line": {"level": 2}})
        mid = make_framework(2, "line", state_root=str(Path(self.tmp.name) / "line-policy"))
        self.addCleanup(mid.close)
        mid.workspace = Node("line", 2, parent="hq")
        mid.workspace.probe_allowed = ["allowed"]
        fake = SimpleNamespace(target_version_ptr=SimpleNamespace(version="2.0"),
                               monitoring={"timeout_sec": 2})
        rows = [
            dict(instance_id="allowed", device_id="d-allowed", enabled=True, can_probe=True),
            dict(instance_id="blocked", device_id="d-blocked", enabled=True, can_probe=True),
        ]
        sample = dict(device_id="d-allowed", result="ok", online=True,
                      sample=dict(online=True, current_version="2.0", target_version="2.0",
                                  version_matches=True, observed_at=time.time(),
                                  attributes={}, health="ready"))
        def inventory(fw):
            return rows if fw.node_id == "line" else []
        def load_instance(iid):
            return fake if iid == "allowed" else None
        with patch("ota.monitoring.inventory", side_effect=inventory), \
             patch("ota.monitoring.probe", return_value=sample), \
             patch.object(mid.store, "load_instance", side_effect=load_instance):
            job = create(self.fw, {"instance_ids": ["allowed", "blocked"]}, timeout_sec=8)
            rid = job["request_id"]
            wait_for(self, self.fw, rid, lambda x: bool(x["tree"]))
            accept_requests(mid, pending_requests(self.fw, "line"), "hq")
            wait_for(self, mid, rid, lambda x: x["status"] == "partial")
            ack = accept_results(self.fw, "line", outgoing_results(mid))
            accept_acks(mid, "hq", ack)
            root = get(self.fw, rid)
        self.assertEqual(root["status"], "partial")
        line = next(node for node in root["tree"] if node["node_id"] == "line")
        self.assertTrue(line["restricted"])
        self.assertIn("1 个请求实例", line["message"])
        self.assertEqual([d["instance_id"] for d in line["devices"]], ["allowed"])
        self.assertEqual(root["summary"]["denied"], 1)

    def test_inventory_error_is_returned_as_node_diagnostic(self):
        with patch("ota.monitoring.inventory", side_effect=OSError("inventory unavailable")):
            job = create(self.fw, "all", timeout_sec=5)
            result = wait_for(self, self.fw, job["request_id"],
                              lambda x: x["status"] == "partial")
        self.assertEqual(result["tree"][0]["status"], "failed")
        self.assertIn("inventory unavailable", result["tree"][0]["message"])
        self.assertEqual(result["summary"]["node_errors"], 1)

    def test_authenticated_branch_and_source_path_validation(self):
        mid, _ = self.topology()
        with patch("ota.monitoring.inventory", return_value=[]):
            job = create(self.fw, "all", timeout_sec=10)
            rid = job["request_id"]
            wait_for(self, self.fw, rid, lambda x: bool(x["tree"]))
        malformed = dict(request_id=rid, node_id="other", revision=1, complete=True,
                         records=[dict(sequence=1, record=dict(node_id="other"))])
        with self.assertRaises(ValueError):
            accept_results(self.fw, "line", [malformed])
        with self.assertRaises(ValueError):
            accept_requests(mid, [{"request_id": rid, "root_node": "hq",
                                   "scope": "all", "expires_at": time.time() + 5}], "intruder")

    def test_polling_a_persisted_job_resumes_its_worker(self):
        from ota.cascade_probe import _new
        from ota.probe_records import save
        self.fw.workspace = Node("hq", 1)
        now = self.fw.clock()
        rid = "probe-restart-check"
        job = _new(self.fw, rid, self.fw.node_id, {}, now + 5, "")
        with self.fw.store.transaction():
            save(self.fw, job, initialize=True)
        with patch("ota.cascade_probe._wake"):
            snapshot = create(self.fw, "all", timeout_sec=5)
        # create returned a different job. Verify an existing job can start work
        # solely from the next GET, as happens when the process restarted.
        self.assertEqual(snapshot["status"], "pending")
        with patch("ota.monitoring.inventory", return_value=[]):
            resumed = get(self.fw, rid)
            done = wait_for(self, self.fw, rid, lambda x: x["status"] == "complete")
        self.assertEqual(resumed["request_id"], rid)
        self.assertEqual(done["summary"]["nodes"], 1)

    def test_slow_inventory_does_not_hold_the_store_lock(self):
        import threading
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def slow_inventory(_fw):
            entered.set()
            release.wait(2)
            return []
        with patch("ota.monitoring.inventory", side_effect=slow_inventory):
            job = create(self.fw, "all", timeout_sec=5)
            self.assertTrue(entered.wait(1))
            start = time.monotonic()
            snapshot = get(self.fw, job["request_id"])
            self.assertLess(time.monotonic() - start, .25)
            self.assertEqual(snapshot["status"], "pending")
            release.set()
            result = wait_for(self, self.fw, job["request_id"], lambda x: x["status"] == "complete")
        self.assertEqual(result["summary"]["nodes"], 1)

    def test_130_devices_are_sent_in_replay_safe_batches(self):
        from types import SimpleNamespace
        self.fw.workspace = Node("hq", 1, children={"line": {"level": 2}})
        mid = make_framework(2, "line", state_root=str(Path(self.tmp.name) / "line-batch"))
        self.addCleanup(mid.close)
        mid.workspace = Node("line", 2, parent="hq")
        mid.workspace.probe_allowed = ["pack"]
        fake = SimpleNamespace(target_version_ptr=SimpleNamespace(version="2.0"),
                               monitoring={"timeout_sec": 2})
        rows = [dict(instance_id="pack", device_id=f"d{i}", enabled=True, can_probe=True)
                for i in range(1, 131)]
        def inventory(fw):
            return rows if fw.node_id == "line" else []
        def sample(_fw, iid, did, *args, **kwargs):
            return dict(device_id=did, result="ok", online=True, error="", sample=dict(
                online=True, current_version="2.0", target_version="2.0", version_matches=True,
                observed_at=time.time(), attributes={"channel": "stable"}, health="ready"))
        with patch("ota.monitoring.inventory", side_effect=inventory), \
             patch("ota.monitoring.probe", side_effect=sample), \
             patch.object(mid.store, "load_instance", return_value=fake):
            root_job = create(self.fw, "all", timeout_sec=10)
            rid = root_job["request_id"]
            wait_for(self, self.fw, rid, lambda x: bool(x["tree"]))
            requests = pending_requests(self.fw, "line")
            self.assertEqual(len(requests), 1)
            accept_requests(mid, requests, "hq")
            middle = wait_for(self, mid, rid, lambda x: x["status"] == "complete")
            self.assertEqual(middle["summary"]["received"], 130)

            first = outgoing_results(mid)
            self.assertEqual(len(first), 1)
            self.assertEqual(len(first[0]["records"]), 128)
            first_ack = accept_results(self.fw, "line", first)
            revision_after_first = get(self.fw, rid)["revision"]
            # Simulate a lost reply. The child retransmits the exact first batch.
            replay = outgoing_results(mid)
            self.assertEqual(replay, first)
            replay_ack = accept_results(self.fw, "line", replay)
            self.assertEqual(get(self.fw, rid)["revision"], revision_after_first)
            self.assertEqual(replay_ack, first_ack)
            accept_acks(mid, "hq", replay_ack)

            second = outgoing_results(mid)
            self.assertEqual(len(second[0]["records"]), 3)
            self.assertEqual(second[0]["records"][0]["sequence"], 129)
            final_ack = accept_results(self.fw, "line", second)
            accept_acks(mid, "hq", final_ack)
            final = get(self.fw, rid)
        devices = final["tree"][1]["devices"]
        self.assertEqual({d["device_id"] for d in devices}, {f"d{i}" for i in range(1, 131)})
        self.assertEqual(final["summary"]["received"], 130)
        self.assertEqual(final["status"], "complete")
        self.assertEqual(outgoing_results(mid), [])

    def test_empty_result_batch_is_rejected_as_a_value_error(self):
        self.fw.workspace = Node("hq", 1, children={"line": {"level": 2}})
        with patch("ota.monitoring.inventory", return_value=[]):
            job = create(self.fw, "all", timeout_sec=5)
            wait_for(self, self.fw, job["request_id"], lambda x: bool(x["tree"]))
        malformed = dict(request_id=job["request_id"], node_id="line", revision=1,
                         complete=False, records=[])
        with self.assertRaisesRegex(ValueError, "at least one record"):
            accept_results(self.fw, "line", [malformed])

    def test_late_probe_keeps_its_result_and_marks_the_job_partial(self):
        import threading
        from types import SimpleNamespace
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        fake = SimpleNamespace(target_version_ptr=SimpleNamespace(version="2.0"),
                               monitoring={"timeout_sec": 2})
        row = dict(instance_id="pack", device_id="d1", enabled=True, can_probe=True)
        def slow_probe(_fw, iid, did, *args, **kwargs):
            entered.set()
            release.wait(2)
            return dict(device_id=did, result="failed", error="device did not answer")
        with patch("ota.monitoring.inventory", return_value=[row]), \
             patch("ota.monitoring.probe", side_effect=slow_probe), \
             patch.object(self.fw.store, "load_instance", return_value=fake):
            job = create(self.fw, "all", timeout_sec=1)
            self.assertTrue(entered.wait(1))
            time.sleep(1.05)
            self.assertEqual(get(self.fw, job["request_id"])["status"], "timeout")
            release.set()
            result = wait_for(self, self.fw, job["request_id"], lambda x: x["status"] == "partial")
        self.assertTrue(result["late"])
        self.assertEqual(result["summary"]["received"], 1)
        self.assertEqual(result["tree"][0]["devices"][0]["probe"]["result"], "failed")

    def test_timeout_closes_unstarted_devices_and_keeps_late_inflight_result(self):
        import threading
        from types import SimpleNamespace
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        self.fw.workspace = Node("hq", 1)
        fake = SimpleNamespace(target_version_ptr=SimpleNamespace(version="2.0"),
                               monitoring={"timeout_sec": 2, "concurrency": 1})
        rows = [dict(instance_id="pack", device_id=f"d{i}", enabled=True, can_probe=True)
                for i in range(1, 7)]
        active = {"now": 0, "max": 0}
        guard = threading.Lock()
        def slow_probe(_fw, iid, did, *args, **kwargs):
            with guard:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
            entered.set()
            release.wait(2)
            with guard:
                active["now"] -= 1
            return dict(device_id=did, result="expired", error="probe reached its deadline")
        with patch("ota.monitoring.inventory", return_value=rows), \
             patch("ota.monitoring.probe", side_effect=slow_probe), \
             patch.object(self.fw.store, "load_instance", return_value=fake):
            job = create(self.fw, "all", timeout_sec=1)
            self.assertTrue(entered.wait(1))
            time.sleep(.15)
            self.assertEqual(active["max"], 1)
            time.sleep(1.05)
            self.assertEqual(get(self.fw, job["request_id"])["status"], "timeout")
            release.set()
            result = wait_for(self, self.fw, job["request_id"], lambda x: x["status"] == "partial")
        devices = result["tree"][0]["devices"]
        self.assertEqual(len(devices), 6)
        self.assertEqual(result["summary"]["received"], 6)
        self.assertEqual(sum(d["probe"]["result"] == "expired" for d in devices), 6)
        self.assertTrue(result["late"])
        self.assertEqual(active["max"], 1)

    def test_oversized_device_attributes_are_omitted_and_marked(self):
        from types import SimpleNamespace
        fake = SimpleNamespace(target_version_ptr=SimpleNamespace(version="2.0"),
                               monitoring={"timeout_sec": 2})
        row = dict(instance_id="pack", device_id="d1", enabled=True, can_probe=True)
        sample = dict(device_id="d1", result="ok", online=True, error="", sample=dict(
            online=True, current_version="2.0", target_version="2.0", version_matches=True,
            observed_at=time.time(), attributes={"blob": "x" * 100000}, health="ready"))
        with patch("ota.monitoring.inventory", return_value=[row]), \
             patch("ota.monitoring.probe", return_value=sample), \
             patch.object(self.fw.store, "load_instance", return_value=fake):
            job = create(self.fw, "all", timeout_sec=5)
            result = wait_for(self, self.fw, job["request_id"], lambda x: x["status"] == "partial")
        device = result["tree"][0]["devices"][0]
        self.assertEqual(device["attributes"], {})
        self.assertTrue(device["truncated"])
        self.assertEqual(result["summary"]["truncated"], 1)


    def test_large_direct_child_set_is_bounded_and_marked_truncated(self):
        self.fw.workspace = Node(
            "hq", 1,
            children={f"node-{index:03d}": {"level": 2} for index in range(257)})
        with patch("ota.monitoring.inventory", return_value=[]):
            job = create(self.fw, "all", timeout_sec=5)
            snapshot = wait_for(self, self.fw, job["request_id"], lambda value: bool(value["tree"]))
        self.assertTrue(snapshot["tree"][0]["truncated"])
        self.assertEqual(snapshot["tree"][0]["status"], "partial")
        self.assertEqual(snapshot["summary"]["truncated"], 1)
        self.assertEqual(len(snapshot["pending_nodes"]), 256)
        self.assertEqual(len(pending_requests(self.fw, "node-000")), 1)
        self.assertEqual(pending_requests(self.fw, "node-256"), [])

    def test_remote_declaration_cannot_exceed_the_fanout_limit(self):
        from ota.cascade_probe import accept_results
        self.topology()
        with patch("ota.monitoring.inventory", return_value=[]):
            job = create(self.fw, "all", timeout_sec=5)
            wait_for(self, self.fw, job["request_id"], lambda value: bool(value["tree"]))
        children = {f"edge-{index:03d}": 3 for index in range(257)}
        record = dict(node_id="line", level=2, path=["hq", "line"], expected=0,
                      children=children, status="no_match", message="",
                      restricted=False, truncated=False)
        batch = dict(request_id=job["request_id"], node_id="line", revision=1,
                     complete=False, records=[dict(sequence=1, record=record)])
        with self.assertRaises(ValueError):
            accept_results(self.fw, "line", [batch])

    def test_authenticated_probe_request_rejects_a_forged_parent_path(self):
        mid, _ = self.topology()
        with patch("ota.monitoring.inventory", return_value=[]):
            job = create(self.fw, "all", timeout_sec=5)
            wait_for(self, self.fw, job["request_id"], lambda value: bool(value["tree"]))
        request = dict(request_id=job["request_id"], root_node="hq", scope="all",
                       expires_at=time.time() + 5, path=["other"])
        with self.assertRaises(ValueError):
            accept_requests(mid, [request], "hq")


if __name__ == "__main__":
    unittest.main()
