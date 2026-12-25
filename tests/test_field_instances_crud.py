import importlib.util
import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import yaml

_BUILD_PATH = Path(__file__).resolve().parents[1] / "examples" / "field-ota" / "build_instances.py"
_BUILD_SPEC = importlib.util.spec_from_file_location("field_build_instances", _BUILD_PATH)
_BUILD = importlib.util.module_from_spec(_BUILD_SPEC)
_BUILD_SPEC.loader.exec_module(_BUILD)
generate = _BUILD.generate
from ota_web.server import OtaHandler, WebState


class FieldInstanceCrudTests(unittest.TestCase):
    """Exercise the five field profiles through the public Web configuration API."""

    def _make_source(self, root: Path) -> Path:
        files = {
            "CAN/Glove_OTA_V0.1.0_20261202/install.sh": b"#!/bin/sh\n",
            "CAN/Glove_OTA_V0.1.0_20261202/TO-Glove_V0.1.0.fw": b"can-010",
            "CAN/Glove_OTA_V0.1.1_20261203/install.sh": b"#!/bin/sh\n",
            "CAN/Glove_OTA_V0.1.1_20261203/TO-Glove_V0.1.1.fw": b"can-011",
            "UART/HUB_Connection_V1.0.7.hex": b"uart-107",
            "UART/HUB_Connection_V1.0.8.hex": b"uart-108",
            "UART/ota_update_gripper.py": b"print('sim')\n",
            "DEB/puppeteer-driver_V1.0.2.deb": b"deb-102",
            "DEB/puppeteer-driver_V1.0.3.deb": b"deb-103",
            "USB/DA-Glove_V1.2.8.hex": b"usb-128",
            "USB/DA-Glove_V1.2.9.hex": b"usb-129",
            "USB/ota_update_glove.py": b"print('sim')\n",
            "网口/aiplc_v118_h880a_app.bin": b"net-118",
            "网口/aiplc_v119_h880a_app.bin": b"net-119",
            "网口/cmd_update.bin": b"cmd",
        }
        for name, data in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return root

    @staticmethod
    def _request(base, path, method="GET", body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = Request(base + path, data=data,
                          headers={"Content-Type": "application/json"}, method=method)
        try:
            with urlopen(request, timeout=10) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    @staticmethod
    def _payload(raw):
        target = raw["target_version_ptr"]
        script = raw["script_ref"]
        selector = raw.get("device_selector", {})
        return {
            "instance_id": raw["instance_id"],
            "device_type": raw["device_type"],
            "type_id": raw["type_id"],
            "version_set": target["version_set"],
            "version": target["version"],
            "artifact_hash": target.get("artifact_hash", ""),
            "script_set_id": script["script_set_id"],
            "script_version": script["script_version"],
            "script_hash": script.get("script_hash", ""),
            "script_source": script.get("source", "ops_maintained"),
            "script_dir": script.get("script_dir", ""),
            "program": script.get("program", {}),
            "strategy": raw.get("strategy", {}),
            "match_labels": selector.get("match_labels", {}),
            "exclude_device_ids": selector.get("exclude_device_ids", []),
            "targets": raw.get("targets", []),
            "monitoring": raw.get("monitoring", {}),
        }

    def test_five_profiles_can_be_added_and_removed_manually(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = self._make_source(root / "source")
            output = root / "generated"
            config_root, _ = generate(source, output, devices=2)
            instance_files = sorted((config_root / "instances").glob("*.yaml"))
            self.assertEqual(len(instance_files), 5)
            payloads = [self._payload(yaml.safe_load(path.read_text(encoding="utf-8")))
                        for path in instance_files]
            self.assertEqual({p["instance_id"] for p in payloads}, {
                "field-glove-can", "field-gripper-uart", "field-puppeteer-deb",
                "field-glove-usb", "field-aiplc-network"})
            categories = {p["type_id"] for p in payloads}
            self.assertEqual(categories, {"mcu_firmware", "linux_package", "network_bundle"})

            class Endpoint(OtaHandler):
                state = WebState(str(root / "state"), node_id="field-crud",
                                 config_root=str(config_root), writable=True)

            with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                base = "http://127.0.0.1:%d" % server.server_port
                try:
                    status, response = self._request(base, "/api/ota/config/instances")
                    self.assertEqual(status, 200)
                    self.assertEqual(len(response["data"]), 5)
                    archive_count = len(list((config_root / "manifests").glob("*.json")))

                    for path in sorted((config_root / "manifests").glob("*.json")):
                        status, response = self._request(
                            base, "/api/ota/versions/publish", "POST", {"path": path.name})
                        self.assertEqual(status, 200, response)
                    for payload in payloads:
                        status, response = self._request(
                            base, "/api/ota/config/program-preview", "POST",
                            {"script_dir": payload["script_dir"]})
                        self.assertEqual(status, 200, response)
                        status, response = self._request(
                            base, "/api/ota/config/instances", "POST", payload)
                        self.assertEqual(status, 200, response)
                        self.assertEqual(response["data"]["instance_id"], payload["instance_id"])
                        status, response = self._request(
                            base, "/api/ota/instances/" + payload["instance_id"])
                        self.assertEqual(status, 200)
                        self.assertEqual(response["data"]["type_id"], payload["type_id"])
                        script_dir = response["data"]["script_ref"]["script_dir"]
                        self.assertTrue((Path(script_dir) / "script.yaml").is_file())
                        # Editing a live instance supplies the resolved directory. Keep YAML portable.
                        status, response = self._request(base, "/api/ota/config/instances", "POST",
                                                         dict(payload, script_dir=script_dir))
                        self.assertEqual(status, 200, response)
                        file = config_root / "instances" / (payload["instance_id"] + ".yaml")
                        saved = yaml.safe_load(file.read_text("utf8"))
                        self.assertEqual(saved["script_ref"]["script_dir"], payload["script_dir"])
                        status, response = self._request(
                            base, "/api/ota/runs/preview", "POST",
                            {"instance_id": payload["instance_id"], "target_version": payload["version"]})
                        self.assertEqual(status, 200, response)
                        self.assertEqual(len(response["data"]["targets"]), 2)

                    status, response = self._request(base, "/api/ota/config/plan")
                    self.assertEqual(status, 200)
                    self.assertTrue(response["data"]["ok"], response)

                    for payload in payloads:
                        status, response = self._request(
                            base, "/api/ota/config/instances/" + payload["instance_id"] + "/delete",
                            "POST", {"instance_id": payload["instance_id"], "operator": "crud-test"})
                        self.assertEqual(status, 200, response)

                    status, response = self._request(base, "/api/ota/config/instances")
                    self.assertEqual(status, 200)
                    self.assertEqual(response["data"], [])
                    self.assertEqual(len(list((config_root / "manifests").glob("*.json"))), archive_count)

                    # The identifier is reusable after an explicit delete.
                    status, response = self._request(
                        base, "/api/ota/config/instances", "POST", payloads[0])
                    self.assertEqual(status, 200, response)
                    status, response = self._request(
                        base, "/api/ota/config/instances/" + payloads[0]["instance_id"] + "/delete",
                        "POST", {"instance_id": payloads[0]["instance_id"]})
                    self.assertEqual(status, 200, response)
                finally:
                    server.shutdown()
                    thread.join()
                    Endpoint.state.fw().close()


if __name__ == "__main__":
    unittest.main()
