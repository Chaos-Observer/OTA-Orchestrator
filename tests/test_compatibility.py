import unittest

from ota.models import DeviceTask, TaskState


class LegacyDataclassCompatibility(unittest.TestCase):
    def test_device_task_legacy_positional_timestamp_order(self):
        task = DeviceTask(
            "task", "device", TaskState.RUNNING, 2, 3, "1.0", "nonce", True,
            {"accepted": True}, "E1", "log", True, "2025-01-02T03:04:05Z",
            1735787045.0, "worker-1", 1735787100.0, {"program": "ota"},
            {"address": "192.0.2.5"}, ["bus-1"], "apply", 70,
        )
        self.assertEqual(task.last_ts, "2025-01-02T03:04:05Z")
        self.assertEqual(task.updated_at, 1735787045.0)
        self.assertEqual(task.claimed_by, "worker-1")
        self.assertEqual(task.stage, "apply")
        self.assertEqual(task.progress, 70)
        self.assertEqual(task.message, "")


if __name__ == "__main__":
    unittest.main()
