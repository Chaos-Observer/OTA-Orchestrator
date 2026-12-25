import unittest

from ota.sync import MAX_BODY, _bounded_reply


class CascadeReplyBudgetTests(unittest.TestCase):
    def test_drops_replayable_probe_fields_before_campaign_requests(self):
        reply = {
            "ack": {"node_id": "hq", "sequence": 1, "accepted": True},
            "requests": [{"uid": "campaign-1", "route": ["line"]}],
            "probe_acks": [{"request_id": "probe-1", "revision": 1}],
            "probe_requests": [{"request_id": "probe-2", "scope": {"node_ids": ["n" * MAX_BODY]}}],
            "queries": {"campaign-2": "q" * (MAX_BODY // 2)},
        }
        result = _bounded_reply(reply)
        self.assertLessEqual(len(__import__("json").dumps(result).encode("utf8")), MAX_BODY)
        self.assertEqual(result["ack"]["accepted"], True)
        self.assertEqual(result["requests"], [{"uid": "campaign-1", "route": ["line"]}])
        self.assertEqual(result["probe_requests"], [])

    def test_defers_all_replayable_batches_if_only_the_ack_fits(self):
        reply = {
            "ack": {"node_id": "hq", "sequence": 1, "accepted": True},
            "requests": [{"route": ["x" * MAX_BODY]}],
            "probe_acks": [{"request_id": "probe-1", "revision": 1}],
            "probe_requests": [{"request_id": "probe-2"}],
            "queries": {"campaign": "receipt"},
        }
        result = _bounded_reply(reply)
        self.assertEqual(result["requests"], [])
        self.assertEqual(result["probe_acks"], [])
        self.assertEqual(result["probe_requests"], [])
        self.assertNotIn("queries", result)


if __name__ == "__main__":
    unittest.main()
