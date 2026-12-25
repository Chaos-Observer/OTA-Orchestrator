import tempfile
import time
import unittest
from pathlib import Path

from ota.cascade_probe import accept_requests, accept_results, create, get, outgoing_results, pending_requests
from ota.runtime import make_framework


class CascadeProbeTests(unittest.TestCase):
    def test_one_shot_local_snapshot_is_complete_and_read_only(self):
        with tempfile.TemporaryDirectory() as root:
            fw = make_framework(1, "line", state_root=str(Path(root) / "state"))
            result = create(fw, "all", timeout_sec=5)
            self.assertEqual(result["status"], "complete")
            self.assertTrue(result["request_id"].startswith("probe-"))
            self.assertEqual(result["tree"][0]["node_id"], "line")
            self.assertEqual(get(fw, result["request_id"])["status"], "complete")
            self.assertEqual(pending_requests(fw, "unknown"), [])
            fw.close()

    def test_scope_and_expiry_are_validated(self):
        with tempfile.TemporaryDirectory() as root:
            fw = make_framework(1, "line", state_root=str(Path(root) / "state"))
            with self.assertRaises(ValueError):
                create(fw, {"levels": [0]})
            with self.assertRaises(ValueError):
                create(fw, "all", timeout_sec=121)
            with self.assertRaises(ValueError):
                get(fw, "../bad")
            fw.close()

    def test_child_request_is_idempotent(self):
        with tempfile.TemporaryDirectory() as root:
            fw = make_framework(2, "edge", state_root=str(Path(root) / "state"))
            class WorkspaceStub:
                children = {}
            fw.workspace = WorkspaceStub()
            request = {"request_id": "probe-1234567890abcdef", "root_node": "line",
                       "scope": "all", "expires_at": time.time() + 30}
            accept_requests(fw, [request], "line")
            accept_requests(fw, [request], "line")
            result = get(fw, request["request_id"])
            self.assertEqual(result["status"], "complete")
            self.assertEqual(len(result["tree"]), 1)
            fw.close()


    def test_multilevel_results_are_aggregated_and_idempotent(self):
        with tempfile.TemporaryDirectory() as root:
            fw = make_framework(1, "line", state_root=str(Path(root) / "state"))
            class WorkspaceStub:
                children = {"edge": {"level": 2}}
            fw.workspace = WorkspaceStub()
            created = create(fw, "all", timeout_sec=30)
            rid = created["request_id"]
            tree = [
                {"node_id": "edge", "level": 2, "devices": [], "path": ["edge"]},
                {"node_id": "leaf", "level": 3, "devices": [], "path": ["edge", "leaf"]},
            ]
            result = {"request_id": rid, "node_id": "edge", "level": 2,
                      "tree": tree, "complete": True}
            accept_results(fw, "edge", [result])
            accept_results(fw, "edge", [result])
            snapshot = get(fw, rid)
            self.assertEqual(snapshot["status"], "complete")
            self.assertEqual([node["node_id"] for node in snapshot["tree"]],
                             ["line", "edge", "leaf"])
            self.assertEqual([node["path"] for node in snapshot["tree"]],
                             [["line"], ["line", "edge"], ["line", "edge", "leaf"]])
            self.assertEqual(outgoing_results(fw), [])
            fw.close()

    def test_aggregation_repairs_legacy_flat_descendant_paths(self):
        with tempfile.TemporaryDirectory() as root:
            fw = make_framework(1, "line", state_root=str(Path(root) / "state"))
            class WorkspaceStub:
                children = {"edge": {"level": 2}}
            fw.workspace = WorkspaceStub()
            created = create(fw, "all", timeout_sec=30)
            rid = created["request_id"]
            # Older senders put only the node itself in each path entry.
            tree = [
                {"node_id": "edge", "level": 2, "devices": [], "path": ["edge"]},
                {"node_id": "leaf", "level": 3, "devices": [], "path": ["leaf"]},
            ]
            accept_results(fw, "edge", [{"request_id": rid, "node_id": "edge",
                "level": 2, "tree": tree, "complete": True}])
            snapshot = get(fw, rid)
            self.assertEqual([node["path"] for node in snapshot["tree"]],
                             [["line"], ["line", "edge"], ["line", "edge", "leaf"]])
            fw.close()

    def test_result_must_contain_authenticated_child_and_collision_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            fw = make_framework(1, "line", state_root=str(Path(root) / "state"))
            class WorkspaceStub:
                children = {"edge": {"level": 2}}
            fw.workspace = WorkspaceStub()
            created = create(fw, "all", timeout_sec=30)
            rid = created["request_id"]
            with self.assertRaises(ValueError):
                accept_results(fw, "edge", [{"request_id": rid, "node_id": "edge",
                    "level": 2, "tree": [{"node_id": "other", "level": 2, "devices": [],
                        "path": ["edge", "other"]}],
                    "complete": True}])
            request = {"request_id": rid, "root_node": "other", "scope": "all",
                       "expires_at": time.time() + 30}
            with self.assertRaises(ValueError):
                accept_requests(fw, [request], "edge")
            fw.close()

    def test_expired_incoming_request_is_ignored(self):
        with tempfile.TemporaryDirectory() as root:
            fw = make_framework(2, "edge", state_root=str(Path(root) / "state"))
            class WorkspaceStub:
                children = {}
            fw.workspace = WorkspaceStub()
            request = {"request_id": "probe-1234567890abcdef", "root_node": "line",
                       "scope": "all", "expires_at": time.time() - 1}
            accept_requests(fw, [request], "line")
            with self.assertRaises(ValueError):
                get(fw, request["request_id"])
            fw.close()

if __name__ == "__main__":
    unittest.main()
