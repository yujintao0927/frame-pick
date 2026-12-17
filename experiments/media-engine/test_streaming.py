"""Run as a script to exercise both isolated scales."""

import unittest

import streaming


class StreamingTest(unittest.TestCase):
    def test_short_then_extended(self):
        for seconds in (2, 12):
            with self.subTest(seconds=seconds):
                result = streaming.experiment(seconds)
                self.assertEqual(len(result["probe"]), 10)
                self.assertEqual(result["verify"]["frames"], seconds * 250)
                self.assertEqual(result["verify"]["samples"], seconds * 480000)
                self.assertEqual(result["failure"]["code"], "DECODE_FAILED")
                self.assertFalse(result["failure"]["retryable"])
                self.assertEqual(result["wrongPlan"]["code"], "TIMELINE_MISMATCH")
                self.assertFalse(result["wrongPlan"]["retryable"])
                self.assertEqual(result["cancel"]["state"], "cancelled")
                self.assertEqual(result["exactMatches"], 10)
                self.assertEqual(result["proxyMisses"], 10)
                self.assertEqual(result["status"], "published")


if __name__ == "__main__":
    unittest.main()
