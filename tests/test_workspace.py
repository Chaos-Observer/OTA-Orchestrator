"""Workspace lifecycle and actual loopback HTTP exchanges, without running a Web UI."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from examples.mock_fleet import devices, generate, load_site
from ota import Executor, Workspace, create_bundle, import_bundle, make_framework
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

    def test_identity_survives_daemon_and_web_attachment(self):
        identity = {"role": "line", "rack": 4}
        ws = Workspace(self.ws.home, dict(self.ws.spec, identity=identity))
        # The daemon and WebState construct a framework before attaching node.yaml.
        with make_framework(ws.level, ws.node, state_root=str(ws.state)) as fw:
            ws.attach(fw)
            self.assertEqual(fw.cascade_report()["node_attributes"], identity)
            self.assertIsNot(fw.node_attributes, ws.identity)
        web = WebState(str(ws.state), ws.level, ws.node, config_root=str(ws.config))
        web.workspace = ws
        handler = object.__new__(OtaHandler)
        handler.state = web
        with web.fw():
            for path in ("health", "meta", "workspace"):
                self.assertEqual(handler._api("GET", path, {}, {})["identity"], identity)
        with ws.framework(node_attributes={"role": "override"}) as explicit:
            self.assertEqual(explicit.node_attributes, {"role": "override"})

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

    def test_streams_are_strict_configurable_and_disabled_is_quiet(self):
        spec = dict(self.ws.spec)
        spec["identity"] = {"role": "edge", "site": "factory-a", "line": "line-01"}
        spec["cascade"] = {
            "interval_sec": 1,
            "stale_after_sec": 10,
            "streams": {
                "mode": "disabled",
                "upstream": {"id": "line", "level": 2,
                             "endpoint": "http://127.0.0.1:8443", "token_env": "LINE_TOKEN"},
                "downstream": [
                    {"id": "cell-a", "level": 4, "required": True, "token_env": "CELL_A"},
                    {"id": "cell-b", "level": 4, "required": False, "token_env": "CELL_B"},
                ],
            },
        }
        ws = Workspace(self.ws.home, spec)
        self.assertEqual(ws.stream_mode, "disabled")
        self.assertEqual(sorted(ws.downstream), ["cell-a", "cell-b"])
        self.assertEqual(ws.identity["site"], "factory-a")
        with patch.dict(os.environ, LINE_TOKEN="line-key"):
            with ws.framework() as fw, CascadeRuntime(fw) as runtime:
                self.assertIsNone(runtime.worker)
                self.assertIsNone(runtime.server)
                self.assertEqual(runtime.step()["disabled"], True)

        # A configured upstream peer must remain inert when only downstream is
        # enabled, including an explicit attempt to run the reporting step.
        ws.cascade["parent"] = {
            "id": "line", "level": 2,
            "endpoint": "http://127.0.0.1:1", "token_env": "LINE_TOKEN",
        }
        ws.stream_mode = "downstream"
        ws.streams_configured = True
        with ws.framework() as fw, patch.dict(os.environ, LINE_TOKEN="line-key"):
            runtime = CascadeRuntime(fw)
            self.assertEqual(runtime.step(), {
                "disabled": True, "reason": "upstream_not_enabled",
                "node_id": fw.node_id, "stream_mode": "downstream",
            })
        upstream_spec = dict(self.ws.spec)
        upstream_spec["level"] = 3
        upstream_spec["cascade"] = {"streams": {
            "mode": "upstream",
            "upstream": {"id": "line", "level": 2,
                         "endpoint": "http://127.0.0.1:9", "token_env": "LINE_TOKEN"},
            "downstream": [{"id": "cell", "level": 4,
                             "token_env": "UNSET_CHILD_TOKEN"}],
        }}
        with patch.dict(os.environ, LINE_TOKEN="line-key", clear=False):
            explicit = Workspace(self.ws.home, upstream_spec)
            with explicit.framework() as fw:
                runtime = CascadeRuntime(fw)
                self.assertIsNone(runtime.server)
                runtime.__exit__(None, None, None)

        bad = dict(spec)
        bad["cascade"] = {"streams": {"mode": "push", "downstream": [{"level": 4}]}}
        with self.assertRaises(ValueError):
            Workspace(self.ws.home, bad)
        bad["cascade"] = {"streams": {"mode": "push", "downstream": [
            {"id": "cell-a", "level": 4}, {"id": "cell-a", "level": 5}]}}
        with self.assertRaises(ValueError):
            Workspace(self.ws.home, bad)
        bad["cascade"] = {"streams": {"mode": [], "downstream": []}}
        with self.assertRaisesRegex(ValueError, "mode must be a string"):
            Workspace(self.ws.home, bad)
        bad["cascade"] = {"streams": {
            "upstream": {"id": "line", "level": 2, "endpoint": "http://127.0.0.1"},
            "up": {"id": "other", "level": 2, "endpoint": "http://127.0.0.1"},
        }}
        with self.assertRaisesRegex(ValueError, "only one"):
            Workspace(self.ws.home, bad)
        bad["cascade"] = {
            "listen": {"port": 1},
            "streams": {"mode": "downstream", "downstream": [
                {"id": "cell-a", "level": 4}], "listen": {"port": 2}},
        }
        with self.assertRaisesRegex(ValueError, "conflicts"):
            Workspace(self.ws.home, bad)

    @patch.dict(os.environ, CELL_A_TOKEN="cell-a-key", CELL_B_TOKEN="cell-b-key")
    def test_single_upstream_and_multiple_downstream_streams(self):
        root_spec = dict(self.ws.spec)
        root_spec["id"] = "hq"
        root_spec["level"] = 1
        root_spec["cascade"] = {
            "streams": {"mode": "downstream", "downstream": [
                {"id": "cell-a", "level": 2, "token_env": "CELL_A_TOKEN"},
                {"id": "cell-b", "level": 2, "token_env": "CELL_B_TOKEN"},
            ]},
            "listen": {"port": 0},
        }
        root = Workspace(self.root / "hq", root_spec)
        child_workspaces = []
        for child_id, token_env in (("cell-a", "CELL_A_TOKEN"), ("cell-b", "CELL_B_TOKEN")):
            base = Workspace.init(self.root / child_id, child_id, 2)
            child_spec = dict(base.spec)
            child_spec["identity"] = {"role": "cell", "cell_id": child_id}
            child_spec["cascade"] = {"streams": {"mode": "upstream", "upstream": {
                "id": "hq", "level": 1, "endpoint": "http://127.0.0.1:0",
                "token_env": token_env,
            }}}
            child_workspaces.append(Workspace(base.home, child_spec))
        with root.framework() as top, CascadeRuntime(top) as receiver:
            self.assertIsNotNone(receiver.server)
            self.assertIsNone(receiver.worker)
            port = receiver.server.server_port
            for child in child_workspaces:
                child.upstream["endpoint"] = "http://127.0.0.1:%d" % port
                with child.framework() as fw:
                    client = CascadeRuntime(fw)
                    ack = client.step()
                    self.assertTrue(ack["accepted"])
            self.assertEqual(set(top.child_statuses()), {"cell-a", "cell-b"})
            self.assertEqual(top.child_statuses()["cell-a"]["report"]["node_attributes"]["cell_id"], "cell-a")

    @patch.dict(os.environ, ROOT_TO_LINE="root-key", LINE_TO_CELL="line-key")
    def test_explicit_bidirectional_streams_relay_three_levels(self):
        top_base = Workspace.init(self.root / "top", "hq", 1)
        top_spec = dict(top_base.spec)
        top_spec["identity"] = {"role": "hub", "site": "factory-a"}
        top_spec["cascade"] = {
            "streams": {"mode": "downstream", "downstream": [
                {"id": "line", "level": 2, "token_env": "ROOT_TO_LINE"},
            ]},
            "listen": {"host": "127.0.0.1", "port": 0},
        }
        top = Workspace(top_base.home, top_spec)

        mid_base = Workspace.init(self.root / "middle", "line", 2)
        mid_spec = dict(mid_base.spec)
        mid_spec["identity"] = {"role": "line", "site": "factory-a", "line": "line-01"}
        mid_spec["cascade"] = {
            "streams": {
                "mode": "bidirectional",
                "upstream": {"id": "hq", "level": 1,
                             "endpoint": "http://127.0.0.1:0", "token_env": "ROOT_TO_LINE"},
                "downstream": [
                    {"id": "cell", "level": 3, "token_env": "LINE_TO_CELL"},
                ],
            },
            "listen": {"host": "127.0.0.1", "port": 0},
        }
        middle = Workspace(mid_base.home, mid_spec)

        cell_base = Workspace.init(self.root / "cell", "cell", 3)
        cell_spec = dict(cell_base.spec)
        cell_spec["identity"] = {"role": "cell", "site": "factory-a", "cell": "cell-01"}
        cell_spec["cascade"] = {"streams": {"mode": "upstream", "upstream": {
            "id": "line", "level": 2, "endpoint": "http://127.0.0.1:0",
            "token_env": "LINE_TO_CELL",
        }}}
        cell = Workspace(cell_base.home, cell_spec)

        with top.framework() as top_fw, CascadeRuntime(top_fw) as top_listener:
            mid_spec["cascade"]["streams"]["upstream"]["endpoint"] = (
                "http://127.0.0.1:%d" % top_listener.server.server_port)
            middle = Workspace(mid_base.home, mid_spec)
            with middle.framework() as mid_fw:
                mid_listener = CascadeRuntime(mid_fw)
                mid_listener.parent = None  # Drive each stream explicitly in the test.
                with mid_listener:
                    cell_spec["cascade"]["streams"]["upstream"]["endpoint"] = (
                        "http://127.0.0.1:%d" % mid_listener.server.server_port)
                    cell = Workspace(cell_base.home, cell_spec)
                    with cell.framework() as cell_fw:
                        leaf_ack = CascadeRuntime(cell_fw).step()
                    self.assertTrue(leaf_ack["accepted"])
                    leaf_report = mid_fw.child_statuses()["cell"]["report"]
                    self.assertEqual(leaf_report["node_attributes"]["cell"], "cell-01")

                    upper_ack = CascadeRuntime(mid_fw).step()
                    self.assertTrue(upper_ack["accepted"])
            middle_report = top_fw.child_statuses()["line"]["report"]
            self.assertEqual(middle_report["node_attributes"]["line"], "line-01")
            self.assertEqual(middle_report["level"], 2)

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
