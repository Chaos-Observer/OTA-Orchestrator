"""Exercise the same one-hop protocol through SQLite, transport and the Web API."""
import json
import tempfile
import unittest
from pathlib import Path

from ota import Daemon, InProcessTransport, ScriptResult, make_framework
from ota.cascade import MAX_ISSUES, MAX_REASONS
from ota.rules import load_archive, load_instance


class CascadeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = 0

    def node(self, level, name, ttl=0, directory=None):
        fw = make_framework(level, name, stale_after=ttl, state_root=str(self.root / (directory or name)))
        self.addCleanup(fw.close)
        fw.clock = lambda: self.now
        return fw

    def run_tasks(self, fw, instance, codes):
        cfg = Path(__file__).resolve().parents[1] / "config"
        inst = load_instance(str(cfg / "instances/robot-mcu-v2.yaml"))
        inst.instance_id = instance
        inst.device_selector.member_snapshot = [instance + str(i) for i in range(len(codes))]
        inst.script_ref.program = {}
        fw.register_instance(inst)
        fw.publish_archive(load_archive(str(cfg / "manifests/mcu-2.0.0.json")))
        run = fw.create_run(instance, "operator", "2.0.0")
        for task, code in zip(run.tasks, codes):
            fw.precheck(run.run_id, task.task_id, "A", ["A"])
            result = ScriptResult(task.task_id, "FAILED" if code else "SUCCESS",
                                  current_version="2.0.0", self_accept_result={"passed": True},
                                  timestamp="2026-01-01T00:00:00Z", nonce="abc", error_code=code,
                                  stage="verify", message="版本校验失败" if code else "",
                                  log_ref="PRIVATE:local-only")
            self.assertTrue(fw.handle_result(run.run_id, result)[0])
        return run

    def test_multilevel_local_and_siblings_keep_origin(self):
        root, mid = self.node(1, "root"), self.node(2, "line")
        failed, ok = self.node(3, "left"), self.node(3, "right")
        rid = self.run_tasks(failed, "motor", ["MISCOMPARE", ""]).run_id
        self.run_tasks(ok, "motor", [""])
        self.run_tasks(mid, "controller", [""])
        self.assertTrue(failed.report_up(mid)["accepted"])
        ok.report_up(mid)
        mid.close()
        mid = self.node(2, "line")
        self.assertTrue(mid.report_up(root)["accepted"])
        summary = root.cascade_status()
        self.assertEqual(summary["counts"]["success"], 3)
        self.assertEqual(summary["reasons"], {"MISCOMPARE": 1})
        issue = summary["issues"][0]
        self.assertEqual(issue["path"], ["root", "line", "left"])
        self.assertEqual((issue["run_id"], issue["device_id"], issue["message"]),
                         (rid, "motor0", "版本校验失败"))
        self.assertNotIn("PRIVATE", json.dumps(summary))
        self.run_tasks(failed, "motor", ["", ""])
        failed.report_up(mid)
        mid.report_up(root)
        recovered = root.cascade_status()
        self.assertEqual(recovered["status"], "SUCCESS")
        self.assertNotIn("issues", recovered)
        self.assertEqual(recovered["counts"]["success"], 4)

    def test_replay_does_not_renew_expired_heartbeat(self):
        edge, root = self.node(2, "edge"), self.node(1, "root", 5)
        first = edge.cascade_report("DEGRADED")
        latest = edge.cascade_report("SUCCESS")
        root.receive_report(latest)
        self.now = 6
        self.assertFalse(root.receive_report(latest)["accepted"])
        self.assertEqual(root.receive_report(first)["reason"], "out_of_order")
        self.assertEqual(root.cascade_status()["reasons"], {"STALE": 1})
        edge.close()
        edge = self.node(2, "edge")
        self.assertTrue(edge.report_up(root, "SUCCESS")["accepted"])
        self.assertEqual(root.cascade_status()["status"], "SUCCESS")

    def test_reporting_cap_preserves_exact_totals(self):
        edge, mid, root = self.node(3, "edge"), self.node(2, "mid"), self.node(1, "root")
        self.run_tasks(edge, "devices", ["A"] * 4 + ["X%d" % i for i in range(40)])
        edge.report_up(mid)
        mid.report_up(root)
        summary = root.cascade_status()
        self.assertEqual(summary["issue_count"], 44)
        self.assertEqual(summary["counts"]["failed"], 44)
        self.assertEqual(summary["reasons"]["A"], 4)
        self.assertEqual(len(summary["reasons"]), MAX_REASONS)
        self.assertEqual(summary["other_reasons"], 9)
        self.assertEqual(len(summary["issues"]), MAX_ISSUES)

    def test_report_preserves_runtime_attributes_and_rejects_nested_values(self):
        edge = make_framework(2, "edge", state_root=str(self.root / "edge"),
                              node_attributes={"role": "edge", "site": "factory-a", "line": 1})
        root = make_framework(1, "root", state_root=str(self.root / "root"))
        self.addCleanup(edge.close)
        self.addCleanup(root.close)
        frame = edge.cascade_report("SUCCESS")
        self.assertEqual(frame["node_attributes"]["site"], "factory-a")
        self.assertTrue(root.receive_report(frame)["accepted"])
        self.assertEqual(root.store.load_child_views_meta()["edge"]["report"]["node_attributes"]["line"], 1)
        bad = dict(frame, node_attributes={"nested": {"unsafe": True}}, sequence=frame["sequence"] + 1)
        with self.assertRaises(ValueError):
            root.receive_report(bad)

    def test_invalid_frame_cannot_change_parent(self):
        edge, root = self.node(2, "edge"), self.node(1, "root")
        frame = edge.cascade_report("DEGRADED")
        for patch in ({"level": 1}, {"status": "SUCCESS"}, {"sequence": -1},
                      {"issues": []}, {"reasons": {}}, {"log_ref": "x"},
                      {"issues": [dict(frame["issues"][0], path=["edge", "root"])]}):
            with self.assertRaises(ValueError):
                root.receive_report(dict(frame, **patch))
        self.assertEqual(root.store.load_child_views(), {})

    def test_daemon_channel_separates_audit_and_state(self):
        edge, root = self.node(2, "edge"), self.node(1, "root")
        bus = InProcessTransport()
        bus.subscribe("root/status", root.receive_report)
        edge.append_audit("test", "actor", {"detail": "private"})
        self.run_tasks(edge, "test", ["bad"])
        result = Daemon(edge, transport=bus, cascade_topic="root/status").step()
        self.assertEqual(result["cascade"], {"published": True})
        self.assertEqual([msg["topic"] for msg in bus.sent], ["root/status"])
        self.assertEqual(root.view_status, "DEGRADED")
        self.assertNotIn("private", json.dumps(bus.sent[0]["payload"]))

    def test_web_receiver_readonly_and_duplicate(self):
        from ota_web.server import WebState, OtaHandler, ApiError
        handler = OtaHandler.__new__(OtaHandler)
        handler.state = WebState(str(self.root / "web"), node_id="root")
        self.addCleanup(handler.state.fw().close)
        frame = self.node(2, "remote").cascade_report("DEGRADED")
        with self.assertRaises(ApiError):
            handler._api("POST", "cascade", {}, frame)
        handler.state.writable = True
        self.assertTrue(handler._api("POST", "cascade", {}, frame)["accepted"])
        self.assertFalse(handler._api("POST", "cascade", {}, frame)["accepted"])
        self.assertEqual(handler._api("GET", "cascade", {}, {})["status"], "DEGRADED")

    def test_http_ack_and_replay(self):
        import threading
        from http.server import ThreadingHTTPServer
        from examples.report_http import post
        from ota_web.server import WebState, OtaHandler

        class Endpoint(OtaHandler):
            state = WebState(str(self.root / "web"), node_id="root", writable=True, token="test")

        self.addCleanup(Endpoint.state.fw().close)
        frame = self.node(2, "line").cascade_report("DEGRADED")
        with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
            url = "http://127.0.0.1:%s" % server.server_port
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                with self.assertRaisesRegex(ValueError, "401"):
                    post(url, frame)
                ack = post(url, frame, "test")
                self.assertTrue(ack["accepted"])
                self.assertEqual(ack["upper_view"], "DEGRADED")
                self.assertEqual(post(url, frame, "test")["reason"], "duplicate")
            finally:
                server.shutdown()
                worker.join()

    def test_read_only_snapshot_does_not_write_stale_marker(self):
        root, mid = self.node(1, "root", 5), self.node(2, "line")
        mid.report_up(root, "SUCCESS")
        self.now = 6
        self.assertEqual(root.cascade_status()["reasons"], {"STALE": 1})
        self.assertTrue(root.child_statuses()["line"]["stale"])
        self.assertFalse(root.store.load_child_views_meta()["line"]["stale"])
        self.assertEqual(root.scan_stale(), ["line"])
        self.assertEqual(root.scan_stale(), [])

    def test_other_writer_overrides_old_memory(self):
        upper = self.node(1, "server")
        writer = self.node(1, "server", directory="server")
        edge = self.node(2, "edge")
        edge.report_up(upper, "DEGRADED")
        edge.report_up(writer, "SUCCESS")
        self.assertEqual(upper.recompute_view(), "SUCCESS")

    def test_success_in_another_local_instance_does_not_mask_failure(self):
        edge = self.node(2, "edge")
        self.run_tasks(edge, "A", ["FAIL"])
        self.run_tasks(edge, "B", [""])
        self.assertEqual(edge.cascade_status()["status"], "DEGRADED")
        self.assertEqual(edge.cascade_status()["counts"]["success"], 1)
