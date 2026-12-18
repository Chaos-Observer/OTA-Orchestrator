"""Workspace lifecycle and actual loopback HTTP exchanges, without running a Web UI."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from examples.mock_fleet import devices, generate, load_site
from ota import Executor, Workspace, create_bundle, import_bundle
from ota.campaign import _apply_id, campaigns, submit
from ota.sync import CascadeRuntime
from ota_web.server import ApiError, OtaHandler, WebState


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ws = Workspace.init(self.root / "edge", "edge", 3)

    def install(self, fail=False):
        config = self.root / "source" / "config"
        generate(config, [2], ["1.0.0", "2.0.0", "3.0.0"])
        package = str(self.root / "fleet.tar.gz")
        create_bundle("fleet-01", str(config), package, with_archives=True)
        import_bundle(package, str(self.ws.config), targets=devices(1, 2, "B", fail))
        with self.ws.framework() as fw:
            load_site(fw, self.ws.config)

    def test_restore_after_removing_original_and_retention(self):
        self.install(True)
        with self.ws.framework() as fw:
            first = submit(fw, [], "fleet-01", "2.0.0")
            Executor(fw).execute_ready()
            self.assertIn("MOCK_VERIFY", campaigns(fw)[0]["message"])
        backup = self.root / "snapshot"
        self.ws.backup(backup)
        self.ws.home.rename(self.root / "old")
        restored = Workspace.restore(backup, self.root / "new")
        with restored.framework() as fw:
            self.assertTrue(restored.inspect(fw, check=True)["ok"])
            second = submit(fw, [], "fleet-01", "3.0.0")
            Executor(fw).execute_ready()
            self.assertEqual(campaigns(fw)[0]["status"], "SUCCESS")
        work = restored.home / "work"
        success = work / second["run_id"]
        self.assertEqual(restored.clean(0)["paths"], [str(success)])
        self.assertTrue(success.is_dir())
        restored.clean(0, apply=True)
        self.assertFalse(success.exists())
        self.assertTrue((work / first["run_id"]).exists())
        (backup / "home/node.yaml").write_text("changed", encoding="utf8")
        with self.assertRaises(ValueError):
            Workspace.restore(backup, self.root / "unsafe")
        self.assertFalse((self.root / "unsafe").exists())

    def test_preview_does_not_lock_or_execute_and_rechecks_scope(self):
        from ota.monitoring import inventory, report
        from ota.models import Rollout
        self.install()
        with self.ws.framework() as fw:
            policy = Rollout(mode="staged", batch_size=1, abort_threshold=0)
            before = fw.audit.total_events()
            plan = fw.preview_run("fleet-01", "2.0.0", policy)
            self.assertEqual(plan["waves"], [1, 1])
            self.assertEqual(before, fw.audit.total_events())
            self.assertFalse(fw.store.list_runs())
            self.assertFalse(fw.store.load_instance("fleet-01").locked_by)
            report(fw, "fleet-01", "B-01-0001", dict(online=True, current_version="1.0.0"))
            with self.assertRaisesRegex(ValueError, "重新预览"):
                fw.create_run("fleet-01", "test", "2.0.0", rollout=policy,
                              preview_fingerprint=plan["fingerprint"])
            plan = fw.preview_run("fleet-01", "2.0.0", policy)
            fw.create_run("fleet-01", "test", "2.0.0", rollout=policy,
                          preview_fingerprint=plan["fingerprint"])
            Executor(fw).execute_ready()
            Executor(fw).execute_ready()
            rows = inventory(fw)
            self.assertEqual(rows[0]["latest"]["status"], "SUCCESS")
            self.assertIs(rows[0]["version_matches"], False)
            self.assertIsNone(rows[1]["version_matches"])

    def test_identity_and_listener_constraints(self):
        wrong = Workspace(self.ws.home, dict(self.ws.spec, id="wrong"))
        with self.assertRaises(ValueError):
            wrong.framework()
        with self.assertRaises(ValueError):
            Workspace(self.ws.home, dict(self.ws.spec, cascade={"listen": True}))
        self.ws.cascade["listen"] = {"host": "0.0.0.0"}
        with self.ws.framework() as fw, self.assertRaises(ValueError):
            with CascadeRuntime(fw):
                self.fail("plain HTTP listening on external interface")

    def test_web_missing_required_and_optional_children(self):
        self.ws.children.update(required={"level": 4}, optional={"level": 4, "required": False})
        handler = object.__new__(OtaHandler)
        handler.state = WebState(str(self.ws.state), 3, "edge", writable=True,
                                 config_root=str(self.ws.config))
        handler.state.workspace = self.ws
        with handler.state.fw() as fw:
            view = handler._api("GET", "workspace", {}, {})
            self.assertEqual([c["health"] for c in view["children"]], ["MISSING"] * 2)
            self.assertEqual(fw.cascade_status()["reasons"], {"MISSING": 1})
            with self.assertRaises(ApiError):
                handler._api("POST", "cascade-report", {}, {})
            body = dict(instance="test", version="1", group="wave", route=["required"])
            handler._api("POST", "campaign", {}, body)
            rows = handler._api("GET", "campaign", {"group": "wave"}, {})
            self.assertEqual(rows[0]["status"], "QUEUED")

    @staticmethod
    def link(parent, child, name):
        parent.cascade["listen"] = {"port": 0}
        parent.children[child.node] = dict(level=child.level, token_env=name)
        child.cascade["parent"] = dict(id=parent.node, token_env=name,
                                        endpoint="http://127.0.0.1")

    @staticmethod
    def listener_only(fw):
        # Drive the upstream link explicitly so the test controls every exchange.
        listener = CascadeRuntime(fw)
        listener.parent = None
        return listener

    @staticmethod
    def connect(listener, fw):
        port = listener.server.server_port
        fw.workspace.cascade["parent"]["endpoint"] = "http://127.0.0.1:%d" % port
        return CascadeRuntime(fw)

    def test_web_distinguishes_configured_and_observed_execution(self):
        from ota.daemon import Daemon
        self.ws.spec["execute"] = True
        handler = object.__new__(OtaHandler)
        handler.state = WebState(str(self.ws.state), 3, "edge", config_root=str(self.ws.config))
        handler.state.workspace = self.ws

        def capabilities():
            caps = handler._api("GET", "capabilities", {}, {})
            features = handler._api("GET", "meta", {}, {})["features"]
            for key in ("daemon", "executor", "runtime"):
                self.assertEqual(features[key], caps[key])
            return caps

        with handler.state.fw() as reader, self.ws.framework() as worker:
            self.assertTrue(capabilities()["executor"])
            self.assertFalse(capabilities()["daemon"])
            self.assertEqual(capabilities()["runtime"]["status"], "UNKNOWN")
            observer = Daemon(worker, heartbeat_every=100)
            observer.step()
            self.assertTrue(capabilities()["daemon"])
            self.assertFalse(capabilities()["runtime"]["executor"])
            daemon = Daemon(worker, executor=Executor(worker), heartbeat_every=100)
            daemon.step()
            self.assertTrue(capabilities()["runtime"]["executor"])
            with patch.object(reader, "clock", return_value=reader.clock() + 60):
                self.assertEqual(capabilities()["runtime"]["status"], "STALE")
                self.assertFalse(capabilities()["daemon"])
            self.assertEqual(self.ws.inspect(reader)["runtime"], capabilities()["runtime"])
            observer._record_round("STOPPED")
            self.assertTrue(capabilities()["daemon"])
            daemon._record_round("STOPPED")
            self.assertFalse(capabilities()["daemon"])
            self.assertEqual(capabilities()["runtime"]["status"], "STOPPED")
            daemon.step()
        backup = self.root / "snapshot"
        self.ws.backup(backup)
        restored = Workspace.restore(backup, self.root / "restored")
        with restored.framework() as reader:
            self.assertEqual(restored.inspect(reader)["runtime"]["status"], "UNKNOWN")

    @patch.dict(os.environ, EDGE_TEST="edge-key")
    def test_restored_parent_recovers_receipts_without_reexecution(self):
        self.install()
        parent = Workspace.init(self.root / "line", "line", 2)
        self.link(parent, self.ws, "EDGE_TEST")
        self.ws.allowed.append("fleet-01")
        with parent.framework() as line:
            submit(line, ["edge"], "fleet-01", "2.0.0", uid="recover")
        queued = self.root / "queued"
        # A second request exists in the backup only. Recovery must never create it.
        with parent.framework() as line:
            submit(line, ["edge"], "fleet-01", "3.0.0", uid="never-sent")
        parent.backup(queued)
        with parent.framework() as line, line.store.transaction():
            line.store.conn.execute("DELETE FROM campaigns WHERE id='never-sent'")
        with self.ws.framework() as edge:
            with parent.framework() as line, CascadeRuntime(line) as receiver:
                client = self.connect(receiver, edge)
                client.step()
                client.step()
                self.assertTrue(campaigns(line)[0]["delivered"])
            running = self.root / "running"
            parent.backup(running)
            Executor(edge).execute_ready()
            with parent.framework() as line, CascadeRuntime(line) as receiver:
                self.connect(receiver, edge).step()
                self.assertEqual(campaigns(line)[0]["status"], "SUCCESS")
            for snapshot in (queued, running):
                with self.subTest(snapshot=snapshot.name):
                    copy = Workspace.restore(snapshot, self.root / ("copy-" + snapshot.name))
                    self.link(copy, self.ws, "EDGE_TEST")
                    with copy.framework() as line, CascadeRuntime(line) as receiver:
                        client = self.connect(receiver, edge)
                        client.step()
                        client.step()
                        self.assertEqual(campaigns(line, "recover")[0]["status"], "SUCCESS")
                        if snapshot == queued:
                            self.assertTrue(campaigns(line, "never-sent")[0]["recovering"])
                            self.assertFalse(campaigns(edge, "never-sent"))
                        self.assertEqual(len(edge.store.list_runs()), 1)

    def test_restore_queries_are_bounded_and_independent_of_new_requests(self):
        from ota.campaign import LIMIT, exchange, mark_for_recovery
        self.ws.children["device"] = dict(level=4)
        with self.ws.framework() as fw:
            for i in range(LIMIT + 1):
                submit(fw, ["device"], "abc", "1", uid="old-" + str(i))
            with fw.store.transaction():
                mark_for_recovery(fw)
            submit(fw, ["device"], "abc", "2", uid="new")
            self.assertEqual([r["uid"] for r in exchange(fw, "device", [])], ["new"])
            keys = set()
            for seq in (1, 2):
                queries = {}
                requests = exchange(fw, "device", [], queries=queries, sequence=seq)
                self.assertEqual([r["uid"] for r in requests], ["new"])
                self.assertLessEqual(len(queries), LIMIT)
                keys.update(queries)
            self.assertEqual(keys, {"old-" + str(i) for i in range(LIMIT + 1)})

    def test_confirmation_id_is_bounded_and_stable(self):
        long_preview_id = "p" * 128
        self.assertEqual(_apply_id(long_preview_id), _apply_id(long_preview_id))
        self.assertLessEqual(len(_apply_id(long_preview_id)), 128)
        self.assertNotEqual(_apply_id(long_preview_id), _apply_id(long_preview_id[:-1] + "q"))

    @patch.dict(os.environ, LINE_TEST="line-key", EDGE_TEST="edge-key")
    def test_remote_preview_confirmation_and_change_of_scope(self):
        from ota.campaign import confirm
        from ota.monitoring import report
        self.install()
        hq = Workspace.init(self.root / "hq", "hq")
        mid = Workspace.init(self.root / "line", "line", 2)
        self.link(hq, mid, "LINE_TEST")
        self.link(mid, self.ws, "EDGE_TEST")
        self.ws.allowed.append("fleet-01")
        with hq.framework() as top, mid.framework() as line, self.ws.framework() as edge, \
                CascadeRuntime(top) as receiver, self.listener_only(line) as relay:
            uplink = self.connect(receiver, line)
            client = self.connect(relay, edge)

            def sync():
                uplink.step()
                client.step()
                client.step()
                uplink.step()

            def preview(group):
                request = submit(top, ["line", "edge"], "fleet-01", "2.0.0", group, check="preview")
                with self.assertRaises(ValueError):
                    confirm(top, request["id"])
                sync()
                result = campaigns(top, group)[0]
                self.assertEqual(result["status"], "READY")
                self.assertEqual(result["plan"]["total"], 2)
                self.assertNotIn("fingerprint", result)
                self.assertFalse(edge.store.list_runs())
                return result["id"]

            stale = preview("stale")
            report(edge, "fleet-01", "B-01-0001", {"online": True})
            confirm(top, stale)
            sync()
            self.assertEqual(campaigns(top, "stale")[0]["status"], "REJECTED")
            expired = preview("expiry")
            with patch.object(top, "clock", return_value=top.clock() + 600):
                self.assertEqual(confirm(top, expired)["status"], "REJECTED")
            good = preview("valid")
            first = confirm(top, good)
            self.assertEqual(confirm(top, good)["id"], first["id"])
            sync()
            self.assertEqual(len(edge.store.list_runs()), 1)
            Executor(edge).execute_ready()
            sync()
            self.assertEqual(confirm(top, good)["status"], "SUCCESS")
            self.assertEqual(len(edge.store.list_runs()), 1)

    @patch.dict(os.environ, LINE_TEST="line-key", EDGE_TEST="edge-key")
    def test_three_levels_restart_auth_and_lost_response(self):
        self.install(True)
        hq = Workspace.init(self.root / "hq", "hq")
        mid = Workspace.init(self.root / "line", "line", 2)
        self.link(hq, mid, "LINE_TEST")
        self.link(mid, self.ws, "EDGE_TEST")
        self.ws.allowed.append("fleet-01")
        self.ws.cascade["share_catalog"] = mid.cascade["share_catalog"] = True
        route = ["line", "edge"]
        with hq.framework() as top, mid.framework() as line, \
                CascadeRuntime(top) as receiver, self.listener_only(line) as relay:
            uplink = self.connect(receiver, line)
            submit(top, route, "fleet-01", "2.0.0", uid="once")
            submit(top, route, "blocked", "2.0.0", uid="denied")
            uplink.step()
            with self.ws.framework() as edge:
                client = self.connect(relay, edge)
                client.token = "bad"
                with self.assertRaisesRegex(ValueError, "401"):
                    client.step()
                self.assertEqual(line.cascade_status()["reasons"], {"MISSING": 1})
                client = self.connect(relay, edge)
                client.step()
                self.assertEqual(len(edge.store.list_runs()), 1)
                Executor(edge).execute_ready()
                post = client._post

                def lose_ack(data):
                    post(data)
                    raise TimeoutError()

                with patch.object(client, "_post", side_effect=lose_ack):
                    with self.assertRaises(TimeoutError):
                        client.step()
            with self.ws.framework() as edge:
                self.assertEqual(self.ws.inspect(edge)["pending"], 1)
                self.connect(relay, edge).step()
                self.assertEqual(self.ws.inspect(edge)["pending"], 0)
                self.assertEqual(len(edge.store.list_runs()), 1)
            uplink.step()
            from ota.catalog import descendants
            view = descendants(top)
            self.assertEqual(view[-1]["path"], route)
            self.assertEqual(view[-1]["instances"][0]["total"], 2)
            self.assertNotIn("parameters", str(view))
            failed = submit(top, route, "fleet-01", "2.0.0", uid="once")
            self.assertTrue(failed["done"])
            self.assertIn("MOCK_VERIFY", failed["message"])
            self.assertEqual(top.cascade_status()["issues"][0]["path"], ["hq", *route])
            self.assertEqual(campaigns(top, "denied")[0]["status"], "REJECTED")
            with self.assertRaises(ValueError):
                submit(top, route, "fleet-01", "3.0.0", uid="once")
