"""Offline checks for the editor mapping example."""
import unittest
from copy import deepcopy
from unittest.mock import patch

import director
import editor_probe as probe
import manual


class EditorProbe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = director.read_inputs(director.INPUT)

    def test_review_without_clip_and_local_swap(self):
        report = probe.example(self.rows)
        select, defer, swap = report["examples"]
        self.assertEqual([s["text"] for s in select["sources"]],
                         ["我一共投了十份。", "我一共投了十五份。"])
        self.assertTrue(all(s["clipId"] is None for s in select["sources"]))
        self.assertEqual(select["after"], dict(order=["a"], drop=["b"], review=[]))
        self.assertEqual(defer["after"], defer["before"])
        self.assertEqual(defer["status"], "needsReview")
        self.assertEqual(swap["before"]["order"], ["a", "b", "d"])
        self.assertEqual(swap["after"], dict(order=["d", "b", "a"], drop=["c"], review=[]))
        self.assertEqual(swap["clipOrder"], ["clip-91", "clip-25", "clip-17"])
        self.assertEqual(swap["pending"], ["order:b+d"])
        self.assertFalse(report["written"])
        self.assertEqual(report["rejections"], ["staleRevision", "staleTranscript"])

    def test_changed_context_rejected_before_replay(self):
        head = deepcopy(probe.HEADS["E02"])
        proposal = probe.prepare(self.rows, head, "E02", "order:a+d", "reorder")
        for field, value in (("projectId", "other"), ("revision", "edited"),
                             ("transcriptRef", "new"), ("clipId", "copy"),
                             ("assetId", "another")):
            current = deepcopy(head)
            target = current if field in current else current["bindings"]["d"]
            target[field] = value
            with self.subTest(field=field), patch.object(manual, "apply") as apply:
                with self.assertRaises(ValueError):
                    probe.preview(self.rows, current, proposal)
                apply.assert_not_called()

    def test_deferred_answer_also_expires_on_unselected_source_change(self):
        current = deepcopy(probe.HEADS["E03"])
        proposal = probe.prepare(self.rows, current, "E03", "review:a+b", "defer")
        current["bindings"]["b"]["transcriptRef"] = "replacement"
        with self.assertRaisesRegex(ValueError, "staleTranscript"):
            probe.preview(self.rows, current, proposal)
