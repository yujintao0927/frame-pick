"""Reachability and safe escalation on two self-authored examples."""
import unittest
from copy import deepcopy

import manual
from manual_probe import CASES, encode_row
import reachability_probe as probe
from session_probe import Session


INVENTORY = encode_row("inventory", "核对清单。", [
    ("open", "第一步，核对纸张。"), ("pa", "纸张共十份。"), ("pb", "纸张共九份。"),
    ("next", "第二步，清点人员。"), ("na", "到场共三人。"), ("nb", "到场共五人。")])


def inventory_session(row=INVENTORY):
    head = dict(projectId="demo-list", revision="v1", bindings={
        key: dict(assetId=f"asset-{i}", clipId=f"clip-{i}" if key not in ("pa", "pb", "na", "nb")
                  else None, transcriptRef=f"mock-{i}") for i, key in enumerate(row[0])})
    return Session({"inventory": row}, head, "inventory"), head


class ExplicitPosition(unittest.TestCase):
    paper, people = "review:pa+pb", "review:na+nb"

    def test_both_arrival_orders_and_same_anchor_conflict(self):
        for first, second in ((self.paper, self.people), (self.people, self.paper)):
            s, _ = inventory_session()
            positions = {r["segmentId"]: r for r in s.anchors()}
            self.assertEqual(list(positions), ["open", "next"])
            anchors = {self.paper: positions["open"], self.people: positions["next"]}
            prior = s.finish(s.start(s.action(first, "keepAll", after_ref=anchors[first])))
            self.assertEqual(prior["pending"], [second])
            with self.assertRaisesRegex(ValueError, "ambiguousInsertionOrder"):
                s.start(s.action(second, "keepAll", after_ref=anchors[first]))
            self.assertEqual(s.snapshot(), prior)
            done = s.finish(s.start(s.action(second, "keepAll", after_ref=anchors[second])))
            self.assertEqual(done["after"], dict(order=["open", "pa", "pb", "next", "na", "nb"],
                                                 drop=[], review=[]))
            self.assertEqual(done["pending"], [])
            self.assertEqual(s.anchors(), list(positions.values()))

    def test_no_implicit_placement_or_untrusted_reference(self):
        s, _ = inventory_session()
        initial = s.snapshot()
        ref = s.anchors()[0]
        for bad in (None, dict(ref, segmentDigest="stale"), dict(ref, segmentId="pa")):
            with self.assertRaisesRegex(ValueError, "invalidAnchor"):
                s.action(self.paper, "keepAll", after_ref=bad)
        with self.assertRaisesRegex(ValueError, "invalidAnchor"):
            s.action(self.paper, "select", "pa")
        with self.assertRaisesRegex(ValueError, "invalidAnchor"):
            s.action(self.paper, "defer", after_ref=ref)
        self.assertEqual(s.finish(s.start(s.action(self.paper, "defer"))), initial)

    def test_change_anchor_withdraw_and_late_result(self):
        s, _ = inventory_session()
        first, last = s.anchors()
        token = s.action(self.paper, "select", "pb", after_ref=first)
        first.clear()
        saved = s.finish(s.start(token))
        self.assertEqual(saved["after"]["order"], ["open", "pb", "next"])
        late = s.start(s.action(self.paper, "keepAll", after_ref=s.anchors()[0]))
        moved = s.finish(s.start(s.action(self.paper, "select", "pb", after_ref=last)))
        self.assertEqual(moved["after"]["order"], ["open", "next", "pb"])
        self.assertEqual(moved["after"]["drop"], ["pa"])
        with self.assertRaisesRegex(ValueError, "staleResult"):
            s.finish(late)
        self.assertEqual(s.snapshot(), moved)
        late = s.start(s.action(self.paper, "keepAll", after_ref=last))
        restored = s.finish(s.start(s.action(self.paper, "withdraw")))
        with self.assertRaisesRegex(ValueError, "staleResult"):
            s.finish(late)
        self.assertEqual(restored, inventory_session()[0].snapshot())

    def test_removed_anchor_and_rebound_instance(self):
        retake = next(c for c in CASES if c["name"] == "retake-both-confirm")
        row = encode_row("inventory", retake["brief"], retake["segments"] +
                         [("pa", "纸张共十份。"), ("pb", "纸张共九份。")])
        s, _ = inventory_session(row)
        ta = s.anchors()[0]
        prior = s.finish(s.start(s.action(self.paper, "keepAll", after_ref=ta)))
        with self.assertRaisesRegex(ValueError, "anchorMissing"):
            s.start(s.action("retake:ta+tb", "select", "tb"))
        self.assertEqual(s.snapshot(), prior)
        s.finish(s.start(s.action(self.paper, "withdraw")))
        s.finish(s.start(s.action("retake:ta+tb", "select", "tb")))
        self.assertNotIn(ta, s.anchors())
        with self.assertRaisesRegex(ValueError, "invalidAnchor"):
            s.action(self.paper, "keepAll", after_ref=ta)
        s, head = inventory_session()
        initial = s.snapshot()
        ticket = s.start(s.action(self.paper, "keepAll", after_ref=s.anchors()[0]))
        head["bindings"]["open"]["clipId"] = "copy"
        with self.assertRaisesRegex(ValueError, "staleBinding"):
            s.finish(ticket)
        self.assertEqual(s.snapshot(), initial)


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
        state = manual.build_state({"inventory": INVENTORY}, "inventory")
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
