"""Hardware-independent contract tests for the field-owned protocol 2.0 programs."""
import hashlib
import json
import shutil
import struct
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import yaml

from ota import Executor, Workspace
from ota.rules import load_archive, load_instance
from tests import test_field_instances_crud as fixtures

SITE = Path(__file__).resolve().parents[1] / "examples" / "field-ota" / "onsite"
with patch.object(sys, "path", [str(SITE), *sys.path]):
    import audit_archives
    import can_probe
    import deb_lab
    import inspect_device as reader
    import prepare_nodes
    import stage_release


class CanProbeTests(unittest.TestCase):
    def test_parse_ids_and_ignore_non_data_frames(self):
        self.assertEqual(can_probe.parse_can_id("18"), 18)
        self.assertEqual(can_probe.parse_can_id("0x12"), 18)
        self.assertEqual(can_probe.parse_can_id("018"), 18)
        for value in ("-1", "0x800", "abc", True):
            with self.assertRaises(ValueError):
                can_probe.parse_can_id(value)
        payload = b"\x05\x02\x00\x01\x01\x02"
        raw = can_probe.FRAME.pack(0x12, len(payload), payload.ljust(8, b"\0"))
        self.assertEqual(can_probe.unpack_frame(raw), (0x12, payload))
        for can_id in (can_probe.CAN_RTR_FLAG | 0x12, can_probe.CAN_ERR_FLAG | 0x12,
                       can_probe.CAN_EFF_FLAG | 0x12):
            raw = can_probe.FRAME.pack(can_id, len(payload), payload.ljust(8, b"\0"))
            self.assertIsNone(can_probe.unpack_frame(raw))

    def test_query_accepts_response_on_request_id(self):
        payload = b"\x05\x02\x00\x01\x01\x02"
        frame = can_probe.FRAME.pack(0x12, len(payload), payload.ljust(8, b"\0"))

        class FakeSocket:
            def __init__(self):
                self.sent = []
                self.closed = False

            def setsockopt(self, *args):
                pass

            def bind(self, address):
                self.address = address

            def send(self, data):
                self.sent.append(data)

            def recv(self, size):
                return frame

            def close(self):
                self.closed = True

        sock = FakeSocket()
        with patch.object(can_probe.socket, "socket", return_value=sock), \
                patch.object(can_probe.select, "select", return_value=([sock], [], [])):
            result = can_probe.query("can1", 0x12, 0x13, timeout_ms=100, drain_ms=0)
        self.assertEqual(result["version"], "0.1.1")
        self.assertEqual(result["response_id"], 0x12)
        self.assertTrue(result["rx_id_mismatch"])
        self.assertEqual(len(sock.sent), 2)
        self.assertEqual(can_probe.FRAME.unpack(sock.sent[0])[2][:4], can_probe.STOP_REPORT)
        self.assertEqual(can_probe.FRAME.unpack(sock.sent[1])[2][:3], can_probe.VERSION_QUERY)
        self.assertTrue(sock.closed)

    def test_query_timeout_includes_observed_frames(self):
        class FakeSocket:
            def setsockopt(self, *args): pass
            def bind(self, address): pass
            def send(self, data): pass
            def recv(self, size): return b""
            def close(self): pass
        sock = FakeSocket()
        with patch.object(can_probe.socket, "socket", return_value=sock), \
                patch.object(can_probe.select, "select", return_value=([], [], [])):
            with self.assertRaisesRegex(can_probe.CanProbeError, r"can1.*tx=0x012.*rx=0x013.*no frames"):
                can_probe.query("can1", 0x12, 0x13, timeout_ms=1, drain_ms=0)


class ReaderTests(unittest.TestCase):
    def test_can_response_details_are_preserved_for_diagnostics(self):
        details = reader.parse_can_response(
            "MCU version: V0.1.1\nCAN response: id=0x012 configured_rx=0x013 payload=050200010102\n")
        self.assertEqual(details["response_id"], 18)
        self.assertEqual(details["rx_id"], 19)
        self.assertTrue(details["rx_id_mismatch"])
        self.assertEqual(details["payload"], "050200010102")

        command = reader.read_command("can", {"interface": "can1", "tx_id": "0x12",
                                             "rx_id": "018", "timeout_ms": 1200, "drain_ms": 150})
        self.assertEqual(command[-6:], ["can1", "18", "18", "--timeout-ms", "1200", "--drain-ms", "150"][-6:])

    def test_readback_never_accepts_a_tool_version(self):
        for kind, output in (("can", "version: V1.0.3\nmcu not response"),
                             ("network", "SDK version: V1.2.3"),
                             ("deb", "deinstall ok config-files 1.0.3")):
            with self.assertRaises(ValueError):
                reader.parse_version(kind, output)
        self.assertEqual(reader.parse_version("network", "SDK version: 1.0.0\nMCU version: V1.2.3"),
                         ("1.2.3", "V1.2.3"))
        self.assertEqual(reader.parse_version("uart", "✓ 版本号：V1.2.3_20260101"),
                         ("1.2.3", "V1.2.3_20260101"))

    def test_manual_query_is_isolated_and_does_not_mutate_device(self):
        command = subprocess.CompletedProcess([], 255, stdout="version: V1.0.3\nmcu not response\n", stderr="")
        params = {"category": "can", "interface": "can0", "tx_id": 18, "rx_id": 19}
        with patch.object(reader.subprocess, "run", return_value=command) as run:
            result = reader.inspect(dict(action="probe", parameters=params))
            self.assertEqual(result["status"], "SUCCESS")
            self.assertFalse(result["data"]["online"])
            self.assertIn("mcu not response", result["data"]["attributes"]["reason"])
            self.assertEqual(Path(run.call_args.args[0][2]).name, "can_probe.py")
            self.assertEqual(run.call_args.args[0][3:], ["can0", "18", "19"])
            self.assertFalse(Path(run.call_args.kwargs["cwd"]).exists())
            result = reader.inspect(dict(action="verify_installed", parameters=params))
            self.assertEqual(result["error_code"], "FIELD_QUERY_FAILED")
        with patch.object(reader, "query", side_effect=FileNotFoundError("reader missing")):
            result = reader.inspect(dict(action="probe", parameters=params))
            self.assertEqual(result["error_code"], "FIELD_READER_ERROR")
            self.assertNotIn("data", result)

    def test_usb_retry_reuses_connection_and_only_queries_version(self):
        serial = MagicMock()
        port = serial.return_value.__enter__.return_value
        port.read.side_effect = [b"", b"reply"]
        tool = dict(HEADER=2, FOOTER=3, CMD_GET_VERSION=17,
                    parse_response=lambda raw, code: b"1.2.3" if raw == b"reply" and code == 17 else None)
        with patch.dict(sys.modules, {"serial": SimpleNamespace(Serial=serial)}), \
                patch.object(reader, "serial_port", return_value="/dev/example"), \
                patch.object(reader.runpy, "run_path", return_value=tool), \
                patch.object(reader.time, "monotonic", side_effect=[0, 0, 2, 2, 2]), \
                patch.object(reader.time, "sleep"):
            version, _ = reader.usb_version({"baud": 115200})
        self.assertEqual(version, "1.2.3")
        serial.assert_called_once()
        self.assertEqual([c.args[0] for c in port.write.call_args_list], [bytes([2, 17, 0, 17, 3])] * 2)

    def test_verify_only_and_explicit_mcu_mapping(self):
        ctx = dict(action="verify_installed", parameters=dict(category="usb"),
                   target_version=dict(version="1.119.0"))
        with patch.object(reader, "query", return_value=("1.1.9", "V1.1.9")):
            mismatch = reader.inspect(ctx)
            self.assertEqual(mismatch["error_code"], "FIELD_VERSION_DIFFERENT")
            self.assertEqual(mismatch["current_version"], "1.1.9")
            ctx["parameters"]["category"] = "network"
            unmapped = reader.inspect(ctx)
            self.assertEqual(unmapped["error_code"], "FIELD_VERSION_UNMAPPED")
            self.assertFalse(unmapped["data"]["version_comparable"])
            ctx["parameters"]["reported_versions"] = {"1.1.9": "1.119.0"}
            accepted = reader.inspect(ctx)
            self.assertTrue(accepted["self_accept_result"]["passed"])
            self.assertEqual(accepted["data"]["attributes"]["raw_version"], "V1.1.9")
            self.assertFalse(accepted["data"]["upgrade_allowed"])
        with self.assertRaises(ValueError):
            reader.inspect(dict(ctx, action="flash"))


class FieldDeploymentTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = fixtures.FieldInstanceCrudTests()._make_source(self.root / "materials")
        self.output = self.root / "generated"

    def test_live_and_lab_programs_keep_distinct_capabilities(self):
        (self.source / "网口" / "mcucfg").write_bytes(b"reader")
        for p in (self.source / "CAN").iterdir():
            (p / "mcu_version").write_bytes(b"reader")
        targets = yaml.safe_load((SITE / "targets.example.yaml").read_text("utf8"))
        with self.assertRaises(ValueError):
            prepare_nodes.device_targets("usb", targets["usb"])
        targets["usb"][0]["parameters"]["port"] = "/dev/serial/by-id/test"
        prepare_nodes.build(self.source, self.output, targets)
        from ota.program import resolve
        instances = list(self.output.glob("*/config/instances/*.yaml"))
        self.assertEqual(len(instances), 5)
        for file in instances:
            obj = load_instance(str(file))
            spec = resolve(obj.script_ref.script_dir, extra_entries=["probe"])
            self.assertEqual(spec["workflow"], {"switch": ["verify_installed"]})
            self.assertEqual(obj.monitoring["mode"], "manual")
        can_file = next(p for p in instances if "can" in p.name)
        can_obj = load_instance(str(can_file))
        self.assertEqual(can_obj.targets[0]["parameters"]["interface"], "can1")
        self.assertEqual(can_obj.targets[0]["parameters"]["tx_id"], 18)
        self.assertEqual(can_obj.targets[0]["parameters"]["rx_id"], 18)
        can_script = Path(can_obj.script_ref.script_dir)
        self.assertTrue((can_script / "tools/can_probe.py").is_file())
        self.assertNotIn("mcu_version", {p.name for p in (can_script / "tools").iterdir()})
        prepare_nodes.build(self.source, self.root / "lab", mode="deb-lab")
        lab = load_instance(str(self.root / "lab/level_1/config/instances/lab-deb.yaml"))
        spec = resolve(lab.script_ref.script_dir)
        self.assertEqual(spec["workflow"], {"switch": ["stage", "install_isolated"]})
        with patch.object(deb_lab.platform, "system", return_value="Linux"), \
                patch.object(deb_lab.platform, "machine", return_value="aarch64"), \
                patch.object(deb_lab.os, "geteuid", return_value=0, create=True):
            with self.assertRaisesRegex(ValueError, "unprivileged"):
                deb_lab.install({})

    def test_can_target_validation_is_strict_and_normalizes_ids(self):
        row = {"id": "glove", "parameters": {"interface": "can1", "tx_id": "0x12", "rx_id": 18},
               "resources": ["can1"]}
        normalized = prepare_nodes.device_targets("can", [row])[0]["parameters"]
        self.assertEqual((normalized["tx_id"], normalized["rx_id"]), (18, 18))
        for bad in (
                {**row, "parameters": {**row["parameters"], "interface": "can"}},
                {**row, "parameters": {**row["parameters"], "tx_id": "0x800"}},
                {**row, "parameters": {**row["parameters"], "strict_rx_id": "true"}},
                {**row, "resources": ["can0"]},
        ):
            with self.assertRaises(ValueError):
                prepare_nodes.device_targets("can", [bad])

    def test_real_executor_checks_disk_and_restores_old_release(self):
        prepare_nodes.build(self.source, self.output, mode="delivery")
        ws = Workspace.init(self.root / "node", "line", 1)
        shutil.copytree(self.output / "level_2/config", ws.config, dirs_exist_ok=True)
        # The network and USB fixtures contain synthetic bytes. Exercise only file delivery.
        with ws.framework() as fw:
            for path in (ws.config / "manifests").glob("*.json"):
                fw.publish_archive(load_archive(str(path)))
            fw.register_instance(load_instance(str(ws.config / "instances/stage-usb.yaml")))
            executor = Executor(fw, owner="site-test")

            def execute(run):
                executor.execute_ready(run.run_id)
                completed = fw.get_run(run.run_id)
                self.assertTrue(completed.closed)
                return completed

            def start(version):
                return execute(fw.create_run("stage-usb", "test", version))

            self.assertEqual(start("1.2.8").status.value, "SUCCESS")
            pointer = ws.home / "data/stage-usb/current.json"
            old = pointer.read_bytes()
            artifact = next((ws.config / "archives/vs-field-usb/1.2.9").glob("*.hex"))
            original = artifact.read_bytes()
            artifact.write_bytes(b"!" + original[1:])
            bad = start("1.2.9")
            self.assertEqual(bad.status.value, "DEGRADED")
            self.assertEqual(bad.tasks[0].error_code, "FIELD_DELIVERY_FAILED")
            self.assertEqual(pointer.read_bytes(), old)
            self.assertFalse((pointer.parent / "releases/1.2.9").exists())
            rollback = execute(fw.confirm_rollback(bad.run_id, "test"))
            self.assertEqual(rollback.status.value, "SUCCESS")
            artifact.write_bytes(original)
            good = start("1.2.9")
            self.assertEqual(good.status.value, "SUCCESS")
            self.assertEqual(json.loads(pointer.read_text())["version"], "1.2.9")
            self.assertEqual((pointer.parent / "releases/1.2.9" / artifact.name).read_bytes(), original)
            self.assertEqual(good.tasks[0].execution["data"]["operation"], "files_only")

    def test_incomplete_or_altered_release_never_becomes_active(self):
        dest = self.root / "data"
        dest.mkdir()
        source = self.root / "archives/vs/2.0.0"
        source.mkdir(parents=True)
        (source / "app.bin").write_bytes(b"release")
        row = dict(name="app.bin", relative_path="archives/vs/2.0.0/app.bin", size=7,
                   hash="sha256:" + hashlib.sha256(b"release").hexdigest(), role="payload")
        ctx = dict(action="stage", archive=dict(artifact_list=[row]),
                   target_version=dict(version="2.0.0", hash="sha256:" + "a" * 64),
                   runtime=dict(artifact_dir=str(source), data_dir=str(dest)), context={})
        for rows in ([], [dict(row, name="../invalid")], [row, row], [dict(row, relative_path="other")]):
            with self.assertRaises(ValueError):
                stage_release.deliver(dict(ctx, archive=dict(artifact_list=rows)))
        receipt = stage_release.deliver(ctx)["data"]
        self.assertEqual(stage_release.deliver(ctx)["data"], receipt)
        self.assertFalse((dest / "current.json").exists())
        with self.assertRaises(ValueError):
            stage_release.deliver(dict(ctx, action="verify"))
        (dest / "releases/2.0.0/app.bin").write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "mismatch"):
            stage_release.deliver(dict(ctx, action="verify", context=receipt))
        self.assertFalse((dest / "current.json").exists())

    def test_invalid_vendor_reports_and_hex_checksums(self):
        path = self.root / "firmware.hex"
        path.write_text(":0100000001FE\n:00000001FF\n", encoding="ascii")
        self.assertEqual(audit_archives.check_hex(path)["data_bytes"], 1)
        for text in (":0100000001FF\n:00000001FF", ":0100000001FE", ":00000001FF\n:0100000001FE"):
            path.write_text(text, encoding="ascii")
            with self.assertRaises(ValueError):
                audit_archives.check_hex(path)
        fw = self.root / "firmware.fw"
        fw.write_bytes(b"FWV1" + struct.pack("<III", 1, 2, 3) + bytes(20) + b"ok")
        fw.with_suffix(".txt").write_text("0x00000001 0x00000003 " + hashlib.sha256(fw.read_bytes()).hexdigest())
        self.assertTrue(audit_archives.check_fw(fw)["report_sha256"])
        fw.write_bytes(fw.read_bytes()[:-1] + b"x")
        with self.assertRaises(ValueError):
            audit_archives.check_fw(fw)

    def test_refuse_ambiguous_files_and_exclude_caches(self):
        folder = self.source / "USB"
        (folder / "__pycache__").mkdir()
        (folder / "__pycache__/helper.pyc").write_bytes(b"cached")
        self.assertFalse(any(p.suffix == ".pyc" for _, rows in fixtures._BUILD.discover(self.source, "usb")
                             for p in rows))
        (folder / "tools").mkdir()
        (folder / "tools/ota_update_glove.py").write_bytes(b"ambiguous")
        with self.assertRaisesRegex(ValueError, "duplicate artifact"):
            prepare_nodes.build(self.source, self.output, mode="delivery")
