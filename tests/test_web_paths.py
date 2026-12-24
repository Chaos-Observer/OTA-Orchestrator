import os
import tempfile
import unittest

from ota_web.server import WebState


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


if __name__ == "__main__":
    unittest.main()
