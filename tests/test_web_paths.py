import os
import tempfile
import unittest
import json
import threading
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen

from ota_web.server import MAX_UPLOAD_BODY, OtaHandler, WebState, body_limit


class WebPathBoundaryTests(unittest.TestCase):
    def test_relative_paths_are_resolved_once(self):
        with tempfile.TemporaryDirectory() as root:
            state = os.path.join(root, "state")
            config = os.path.join(root, "config")
            web = WebState(state, config_root=config, script_dir=os.path.join(root, "scripts"),
                           upper_state=os.path.join(root, "upper"))
            self.assertEqual(web.state_root, os.path.abspath(state))
            self.assertEqual(web.config_root, os.path.abspath(config))
            self.assertEqual(web.script_dir, os.path.abspath(os.path.join(root, "scripts")))
            self.assertEqual(web.upper_state, os.path.abspath(os.path.join(root, "upper")))

    def test_versioned_upload_path_keeps_upload_limit(self):
        self.assertEqual(body_limit(OtaHandler._api_path("/api/ota/scripts/upload")), MAX_UPLOAD_BODY)
        self.assertEqual(body_limit(OtaHandler._api_path("/api/scripts/upload")), MAX_UPLOAD_BODY)

    def test_legacy_and_versioned_api_namespaces_share_one_route(self):
        with tempfile.TemporaryDirectory() as root:
            class Endpoint(OtaHandler):
                state = WebState(os.path.join(root, "state"), node_id="edge",
                                 config_root=os.path.join(root, "config"))

            with ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    base = "http://127.0.0.1:%d" % server.server_port
                    values = []
                    for path in ("/api/health", "/api/ota/health", "/api/ota/health/"):
                        with urlopen(base + path) as response:
                            self.assertEqual(response.status, 200)
                            values.append(json.loads(response.read())["data"])
                    self.assertEqual(values[0]["status"], values[1]["status"])
                    self.assertEqual(values[0]["node"], values[1]["node"])
                    with urlopen(base + "/api/meta") as response:
                        legacy = json.loads(response.read())["data"]
                    with urlopen(base + "/api/ota/meta") as response:
                        versioned = json.loads(response.read())["data"]
                    self.assertEqual(legacy["api_base"], "/api/ota")
                    self.assertEqual(legacy["node"], versioned["node"])
                    head = Request(base + "/api/ota/health", method="HEAD")
                    with urlopen(head) as response:
                        self.assertEqual(response.status, 200)
                finally:
                    server.shutdown()
                    thread.join()
                    Endpoint.state.fw().close()


if __name__ == "__main__":
    unittest.main()
