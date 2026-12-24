from pathlib import Path
import unittest


class FieldProfile(unittest.TestCase):
    def test_declares_all_field_categories_and_cascade(self):
        import yaml
        path = Path(__file__).resolve().parents[1] / "examples" / "field-ota" / "profiles.yaml"
        data = yaml.safe_load(path.read_text(encoding="utf8"))
        self.assertEqual(set(data["categories"]), {"can", "uart", "deb", "usb", "network"})
        self.assertEqual(set(data["cascade"]["level_1"]), {"can", "uart", "deb"})
        self.assertEqual(set(data["cascade"]["level_2"]), {"usb", "network"})
        self.assertFalse(data["categories"]["deb"]["params"]["adapter_ready"])
        self.assertFalse(data["categories"]["network"]["params"]["adapter_ready"])

    def test_rehearsal_adapter_has_all_legacy_entries(self):
        root = Path(__file__).resolve().parents[1] / "examples" / "field-ota" / "adapter"
        entries = {"precheck", "fetch_artifacts", "build_manifest", "apply_update",
                   "self_accept", "handle_failure", "handle_rollback"}
        self.assertTrue(all((root / (name + ".py")).is_file() for name in entries))
        self.assertTrue((root / "script.yaml").is_file())


if __name__ == "__main__":
    unittest.main()
