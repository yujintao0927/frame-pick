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

    def test_shared_segment_rounds_in_both_answer_orders(self):
        state = manual.build_state(self.rows, "E02")
        original = deepcopy(state)
        ad, bd = "order:a+d", "order:b+d"
        options = {c["caseId"]: {a["choice"]: a for a in manual.alternatives(state, c)}
                   for c in state["cases"]}
        # Expected joint result for a/d and b/d, independent of arrival order.
        cases = [
            ("keepAll", "keepAll", "abd", []),
            ("keepAll", "reorder", "adb", []),
            ("keepAll", "defer", "abd", [bd]),
            ("reorder", "keepAll", "conflictingLocalOrder", None),
            ("reorder", "reorder", "overlappingLocalCases", None),
            ("reorder", "defer", "dba", [bd]),
            ("defer", "keepAll", "abd", [ad]),
            ("defer", "reorder", "adb", [ad]),
            ("defer", "defer", "abd", [ad, bd]),
        ]
        for left, right, expected, pending in cases:
            pair = [options[ad][left], options[bd][right]]
            for batch in (pair, pair[::-1]):
                with self.subTest(left=left, right=right, first=batch[0]["groupDigest"]):
                    first = manual.apply(state, batch[:1])
                    self.assertEqual(first["pending"], [
                        c["caseId"] for c in state["cases"]
                        if not batch[0]["confirmed"] or c["groupDigest"] != batch[0]["groupDigest"]
                    ])
                    if pending is None:
                        with self.assertRaisesRegex(ValueError, expected):
                            manual.apply(state, batch)
                        self.assertEqual(manual.apply(state, batch[:1]), first)
                    else:
                        result = manual.apply(state, batch)
                        self.assertEqual(result["after"], dict(order=list(expected), drop=["c"], review=[]))
                        self.assertEqual(result["pending"], pending)
                        self.assertEqual(result["moot"], [])
                        self.assertEqual(result["status"], "needsReview" if pending else "replayed")
                        self.assertEqual(manual.apply(state, batch), result)
                    self.assertEqual(state, original)

    def test_withdraw_then_reselect_from_original_plan(self):
        state = manual.build_state(self.rows, "E02")
        ad, bd = state["cases"]
        swap = next(a for a in manual.alternatives(state, ad) if a["choice"] == "reorder")
        keep = next(a for a in manual.alternatives(state, ad) if a["choice"] == "keepAll")
        other = next(a for a in manual.alternatives(state, bd) if a["choice"] == "reorder")
        first = manual.apply(state, [swap])
        self.assertEqual(first["after"]["order"], ["d", "b", "a"])
        self.assertEqual(first["pending"], ["order:b+d"])
        self.assertEqual(manual.apply(state, [swap]), first)
        for repeated in ([swap, swap], [swap, keep]):
            with self.assertRaisesRegex(ValueError, "unknownOrRepeatedGroup"):
                manual.apply(state, repeated)
        withdrawn = manual.apply(state, [])
        self.assertEqual(withdrawn["after"], state["before"])
        self.assertEqual(withdrawn["pending"], ["order:a+d", "order:b+d"])
        updated = manual.apply(state, [keep, other])
        self.assertEqual(updated["after"], dict(order=["a", "d", "b"], drop=["c"], review=[]))
        self.assertEqual(updated["pending"], [])
        self.assertEqual([c["caseId"] for c in updated["orderChanges"]], ["order:b+d"])
        self.assertEqual(manual.apply(state, [keep])["pending"], ["order:b+d"])
        # No draft generation in manual: callers must discard withdrawn answers.
        self.assertEqual(manual.apply(state, [swap]), first)

    def test_reselect_other_take_does_not_accumulate_drops(self):
        state = manual.build_state(self.rows, "E03")
        first, second = [a for a in manual.alternatives(state, state["cases"][0])
                         if a["choice"] == "select"]
        self.assertEqual(manual.apply(state, [first])["after"],
                         dict(order=["a"], drop=["b"], review=[]))
        self.assertEqual(manual.apply(state, [])["after"],
                         dict(order=[], drop=[], review=[["a", "b"]]))
        result = manual.apply(state, [second])
        self.assertEqual(result["after"], dict(order=["b"], drop=["a"], review=[]))
        self.assertEqual(result["pending"], [])
        self.assertEqual(manual.apply(state, [second]), result)

    def test_defer_then_change_revision_requires_new_proposal(self):
        head = probe.HEADS["E03"]
        old = probe.prepare(self.rows, head, "E03", "review:a+b", "defer")
        pending = probe.preview(self.rows, head, old)
        self.assertEqual(pending["pending"], ["review:a+b"])
        edited = dict(head, revision="rev-8")
        with patch.object(manual, "apply") as apply:
            with self.assertRaisesRegex(ValueError, "staleRevision"):
                probe.preview(self.rows, edited, old)
            apply.assert_not_called()
        fresh = probe.prepare(self.rows, edited, "E03", "review:a+b", "defer")
        self.assertEqual(fresh["answer"], old["answer"])
        self.assertEqual(probe.preview(self.rows, edited, fresh)["after"], pending["before"])
        selected = probe.prepare(self.rows, edited, "E03", "review:a+b", "select")
        self.assertEqual(probe.preview(self.rows, edited, selected)["pending"], [])
