"""Reachability and safe escalation on two self-authored examples."""
import unittest
from copy import deepcopy

import manual
from manual_probe import encode_row
import reachability_probe as probe


class Reachability(unittest.TestCase):
    def test_reported_witnesses_replay(self):
        for key, report in probe.experiment().items():
            state = probe.fixture(key)
            self.assertEqual(report["caseIds"], [c["caseId"] for c in state["cases"]])
            for target in report["targets"]:
                witness = target["witness"]
                if target["reach"] == "unreachable":
                    self.assertIsNone(witness)
                    continue
                answers = [next(a for a in manual.alternatives(state, case)
                                if a["choice"] == choice)
                           for case, choice in zip(state["cases"], witness["choices"])
                           if choice is not None]
                result = manual.apply(state, answers)
                self.assertEqual(result["after"]["order"], ["start", *target["order"], "end"])
                self.assertEqual(result["pending"], witness["pending"])
                self.assertEqual(bool(result["pending"]), target["reach"] == "previewOnly")

    def test_independent_review_groups_need_distinct_insertion_points(self):
        row = encode_row("inventory", "核对清单。", [
            ("open", "第一步，核对纸张。"), ("pa", "纸张共十份。"), ("pb", "纸张共九份。"),
            ("next", "第二步，清点人员。"), ("na", "到场共三人。"), ("nb", "到场共五人。")])
        state = manual.build_state({"inventory": row}, "inventory")
        paper, people = [next(a for a in manual.alternatives(state, c)
                              if a["choice"] == "keepAll") for c in state["cases"]]
        for batch in ([paper, people], [people, paper]):
            with self.assertRaisesRegex(ValueError, "ambiguousInsertionOrder"):
                manual.apply(state, batch)
        self.assertEqual(manual.apply(state, [])["pending"], ["review:pa+pb", "review:na+nb"])
        # An editor explicitly locates each group; never infer this from arrival order.
        placed = dict(paper, afterRef=state["sources"]["open"]["ref"])
        for batch in ([placed, people], [people, placed]):
            result = manual.apply(state, batch)
            self.assertEqual(result["after"], dict(order=["open", "pa", "pb", "next", "na", "nb"],
                                                   drop=[], review=[]))
            self.assertEqual(result["pending"], [])

    def test_triangle_counts_and_targets(self):
        report = probe.experiment()["filter"]
        self.assertEqual(report["batches"], 64)
        self.assertEqual(report["outcomes"], dict(replayed=3, needsReview=46,
                                                  overlappingLocalCases=10, conflictingLocalOrder=5))
        self.assertEqual(report["fullyAnswered"], dict(replayed=3, needsReview=14,
                                                       overlappingLocalCases=7, conflictingLocalOrder=3))
        targets = {tuple(row["order"]): row["reach"] for row in report["targets"]}
        self.assertEqual(targets, {
            ("wet", "fold", "place"): "complete",
            ("fold", "wet", "place"): "complete",
            ("wet", "place", "fold"): "complete",
            ("place", "fold", "wet"): "previewOnly",
            ("fold", "place", "wet"): "unreachable",
            ("place", "wet", "fold"): "unreachable",
        })
        self.assertEqual(report["proposal"]["suggestedOrder"],
                         ["start", "fold", "place", "wet", "end"])

    def test_order_pair_cannot_select_either_take(self):
        report = probe.experiment()["cap"]
        self.assertEqual(report["batches"], 4)
        self.assertEqual(report["outcomes"], dict(replayed=2, needsReview=2))
        self.assertEqual(report["fullyAnswered"], dict(replayed=2, needsReview=1))
        self.assertEqual({tuple(t["order"]): t["reach"] for t in report["targets"]},
                         {("take1", "take2"): "complete", ("take2", "take1"): "complete",
                          ("take1",): "unreachable", ("take2",): "unreachable"})
        self.assertEqual(report["proposal"]["preferredRef"]["segmentId"], "take2")
        self.assertNotIn("suggestedOrder", report["proposal"])

    def test_proposal_preserves_baseline_pending_and_all_originals(self):
        for key, report in probe.experiment().items():
            state = probe.fixture(key)
            original = manual.apply(state, [])
            self.assertEqual(report["proposal"]["current"], original)
            self.assertEqual(original["status"], "needsReview")
            self.assertEqual(original["after"], state["before"])
            self.assertEqual(len(original["pending"]), len(state["cases"]))
            self.assertEqual(original["after"]["drop"], [])
            self.assertEqual(report["proposal"]["sources"], [
                state["sources"][k] for k in original["after"]["order"][1:-1]])

    def test_invalid_requests_do_not_change_input(self):
        state = probe.fixture("filter")
        saved = deepcopy(state)
        refs = [state["sources"][k]["ref"] for k in ("fold", "place", "wet")]
        for bad in ([], refs[:1], refs[:2], [refs[0], refs[0], refs[2]],
                    [*refs[:2], state["sources"]["end"]["ref"]],
                    [*refs[:2], dict(refs[2], inputDigest="stale")]):
            with self.assertRaises(ValueError):
                probe.propose(state, "groupOrder", bad)
        with self.assertRaises(ValueError):
            probe.propose(state, "compareTakes", refs[:1])
        self.assertEqual(state, saved)
        pair = probe.fixture("cap")
        for bad in ([], refs[:1], [pair["sources"]["start"]["ref"]]):
            with self.assertRaises(ValueError):
                probe.propose(pair, "compareTakes", bad)
