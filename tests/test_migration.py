"""Exercise migration with generated configurations, real scripts and separate sites."""
import json
import os
import subprocess
import sys
import tempfile
import tarfile
import unittest
from pathlib import Path

from examples.mock_fleet import devices, generate, rehearse, write_json
from ota import Executor, create_bundle, import_bundle, inspect_bundle, make_framework
from ota.rules import load_instance
from ota.bundle import _check_path, _extract_payload


class MigrationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "source"
        self.dest = self.root / "target"
        self.package = str(self.root / "first.tar.gz")
        self.versions = ["1.0.0", "2.0.0", "3.0.0"]
        generate(self.src, [1, 2], self.versions)

    def pack(self, offline=True, keep=False):
        return create_bundle("fleet-01", str(self.src), self.package,
                             with_archives=offline, with_members=keep)

    def test_payload_extraction_rejects_links_and_windows_paths(self):
        archive = self.root / "unsafe.tar.gz"
        with tarfile.open(archive, "w:gz") as tar:
            link = tarfile.TarInfo("payload/scripts/link")
            link.type = tarfile.SYMTYPE
            link.linkname = "../../escape"
            link.mode = 0o777
            tar.addfile(link)

        with tempfile.TemporaryDirectory() as destination:
            with tarfile.open(archive, "r:gz") as tar:
                with self.assertRaisesRegex(ValueError, "regular files"):
                    _extract_payload(tar, tar.getnames(), destination)
            self.assertFalse((Path(destination) / "escape").exists())

        for name in ("payload/../escape", "payload/C:/escape", "payload\\escape"):
            with self.assertRaises(ValueError):
                _check_path(name)

    def test_scoped_package_and_empty_inventory(self):
        self.pack(False)
        content = inspect_bundle(self.package, verify=True)
        self.assertTrue(content["valid"])
        self.assertFalse(any("series-02" in name or "linux_package" in name or
                             "/archives/" in name for name in content["members"]))
        result = import_bundle(self.package, str(self.dest))
        self.assertTrue(result["needs_members"])
        self.assertEqual(result["versions"], self.versions)
        self.assertEqual(load_instance(result["instance_file"]).device_selector.member_snapshot, [])

    def test_preview_and_new_site_cli(self):
        self.pack(keep=True)
        target_file = self.root / "floor.json"
        write_json(target_file, {"targets": devices(1, 3, "B")})

        def cli(*args):
            result = subprocess.run([sys.executable, "-B", "-m", "ota.cli", *args],
                                    env=dict(os.environ, PYTHONUTF8="1"),
                                    capture_output=True, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        args = ["bundle", "import", "--bundle", self.package, "--config-root", str(self.dest),
                "--targets-file", str(target_file)]
        cli(*args, "--dry-run")
        self.assertFalse(self.dest.exists())
        cli(*args)
        state = str(self.root / "runtime")
        cli("init", "--instance", "group-01", "--type", "mcu_firmware",
            "--config-root", str(self.dest), "--state-root", state)
        with make_framework(state_root=state) as fw:
            run = fw.create_run("fleet-01", "test", "2.0.0")
            self.assertEqual([t.device_id for t in run.tasks], ["B-01-0001", "B-01-0002", "B-01-0003"])
            self.assertEqual(run.tasks[-1].parameters["address"], 3)
            Executor(fw).execute_ready()
            self.assertEqual(fw.cascade_status()["counts"]["success"], 3)

    def test_program_parameters_checked_before_writes(self):
        self.pack()
        for targets in ([], [{"id": "missing"}], [{"id": "a", "enabled": False}],
                        [{"id": "a"}, {"id": "a"}]):
            with self.assertRaises(ValueError):
                import_bundle(self.package, str(self.dest), targets=targets)
            self.assertFalse(self.dest.exists())

    def test_missing_and_corrupt_local_payloads(self):
        folder = self.src / "archives/series-01"
        (folder / "1.0.0/sample.bin").unlink()
        info = self.pack()
        self.assertEqual(info["missing_artifacts"], ["archives/series-01/1.0.0/sample.bin"])
        self.assertEqual(len(info["artifacts"]), 2)
        file = folder / "2.0.0/sample.bin"
        file.write_bytes(b"x" * file.stat().st_size)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            self.pack()

    def test_version_conflict_even_with_another_filename(self):
        self.pack()
        old = json.loads((self.src / "manifests/series-01-2.0.0.json").read_text())
        old["manifest_hash"] = "sha256:different"
        write_json(self.dest / "manifests/different.json", old)
        with self.assertRaisesRegex(ValueError, "版本档冲突"):
            import_bundle(self.package, str(self.dest), force=True)
        self.assertFalse((self.dest / "instances").exists())

    def test_conflicting_file_is_not_overwritten(self):
        self.pack()
        file = self.dest / "archives/series-01/3.0.0/sample.bin"
        file.parent.mkdir(parents=True)
        file.write_bytes(b"other")
        with self.assertRaisesRegex(ValueError, "升级文件冲突"):
            import_bundle(self.package, str(self.dest), force=True)
        self.assertEqual(file.read_bytes(), b"other")
        self.assertFalse((self.dest / "instances").exists())

    def test_multisite_upgrade_with_recovery(self):
        outcome = rehearse(self.root / "lab", [1, 2], self.versions)
        failure, recovery = outcome["rounds"]
        self.assertEqual(failure["issues"][0]["device_id"], "B-02-0001")
        self.assertEqual(recovery["counts"]["success"], 3)

    def test_web_preview_and_import(self):
        from ota_web.server import OtaHandler, WebState
        handler = OtaHandler.__new__(OtaHandler)
        handler.state = WebState(str(self.root / "web"), config_root=str(self.dest), writable=True)
        self.addCleanup(handler.state.fw().close)
        for path in ("rules", "types", "manifests", "list", "template-schema"):
            handler._api("GET", "config/" + path, {}, {})
        self.assertFalse(handler._api("GET", "config/plan", {}, {})["ok"])
        self.package = handler.state.bundle_path("demo.tar.gz", False)
        self.pack()
        body = dict(path="demo.tar.gz", targets=devices(1, 2, "B"), dry_run=True)
        plan = handler._api("POST", "bundle/import", {}, body)
        self.assertFalse(self.dest.exists())
        result = handler._api("POST", "bundle/import", {}, dict(body, dry_run=False))
        self.assertEqual(plan["planned"], result["landed"])
        self.assertEqual(result["enabled_targets"], 2)
        self.assertTrue(Path(result["script_dir"]).is_dir())
