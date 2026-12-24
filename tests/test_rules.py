# -*- coding: utf-8 -*-
"""配置加载与规则校验。"""

import os
import unittest

from ota.rules import (load_archive, load_instance, load_rule_template,
                       load_type_template, validate_archive, validate_instance,
                       validate_type_template, ConfigError)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = os.path.join(ROOT, "config")


class TestRules(unittest.TestCase):
    def setUp(self):
        self.rules = load_rule_template(os.path.join(CFG, "rules.schema.yaml"))
        self.tt = load_type_template(os.path.join(CFG, "types", "mcu_firmware.yaml"))
        self.inst = load_instance(os.path.join(CFG, "instances", "robot-mcu-v2.yaml"))

    def test_valid_configs(self):
        self.assertEqual(validate_type_template(self.tt, self.rules), [])
        self.assertEqual(validate_instance(self.inst, self.tt, self.rules), [])
        arc = load_archive(os.path.join(CFG, "manifests", "mcu-2.0.0.json"))
        self.assertEqual(validate_archive(arc, self.tt), [])

    def test_precheck_required(self):
        self.tt.script_entrypoints = [e for e in self.tt.script_entrypoints if e != "precheck"]
        errs = validate_type_template(self.tt, self.rules)
        self.assertTrue(any("precheck" in e for e in errs))

    def test_concurrency_zero_allowed(self):
        self.inst.strategy.concurrency = 0
        self.assertEqual(validate_instance(self.inst, self.tt, self.rules), [])

    def test_template_ranges_are_advisory_but_invalid_limits_are_rejected(self):
        self.tt.allowed_strategy_range = {"timeout_sec": {"min": 10, "max": 20}}
        self.inst.strategy.timeout_sec = 100
        self.assertEqual(validate_instance(self.inst, self.tt, self.rules), [])
        for field, value in (("timeout_sec", 0), ("retry_count", -1), ("concurrency", True)):
            with self.subTest(field=field):
                original = getattr(self.inst.strategy, field)
                setattr(self.inst.strategy, field, value)
                self.assertTrue(any(field in e for e in validate_instance(self.inst, self.tt, self.rules)))
                setattr(self.inst.strategy, field, original)

    def test_custom_type_id_and_extensions_are_open(self):
        import tempfile
        import yaml
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "Vendor.Package-X.yaml")
            raw = {
                "type_id": "Vendor.Package-X",
                "based_on_rule_version": self.rules.rule_version,
                "artifact_format": "vendor.bundle.v3",
                "hash_algorithm": "blake3",
                "script_entrypoints": list(self.tt.script_entrypoints),
                "preconditions": dict(self.tt.preconditions),
                "apply_method": dict(self.tt.apply_method),
                "rollback_method": dict(self.tt.rollback_method),
                "self_accept_probe": dict(self.tt.self_accept_probe),
                "allowed_strategy_range": dict(self.tt.allowed_strategy_range),
                "verification": dict(self.tt.verification),
                "vendor_protocol": {"transport": "proprietary", "family": "package-x"},
            }
            with open(path, "w", encoding="utf-8") as stream:
                yaml.safe_dump(raw, stream, sort_keys=False)
            loaded = load_type_template(path)
            self.assertEqual(loaded.type_id, "Vendor.Package-X")
            self.assertEqual(loaded.extensions["vendor_protocol"]["family"], "package-x")
            self.assertEqual(validate_type_template(loaded, self.rules), [])

    def test_type_id_validation_is_portable_without_blocking_business_names(self):
        from ota.rules import validate_type_id
        for value in ("Vendor.Package-X", "vendor..package", "CAN-fw_v2"):
            self.assertEqual(validate_type_id(value), value)
        for value in ("", "../escape", "a/b", "NUL", "con.txt", "trailing."):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                validate_type_id(value)

    def test_missing_file(self):
        with self.assertRaises(ConfigError):
            load_instance(os.path.join(CFG, "instances", "not_there.yaml"))


if __name__ == "__main__":
    unittest.main()
