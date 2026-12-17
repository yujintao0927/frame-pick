import unittest

import order_diff
import score


def example(order, drop="", review=()):
    return dict(id="x", order=list(order), drop=list(drop), review=[list(g) for g in review])


def reports(label, *items):
    inputs = {"x": dict(segments=[[k, k] for k in "abcd"])}
    labels = {"x": dict(label, id="x")}
    return [score.report(inputs, labels, {}, {"x": r}) for r in items]


class ChangeEvidence(unittest.TestCase):
    def test_error_removed_but_still_failing(self):
        label = dict(before=[["a", "b"], ["b", "c"]])
        a, b = reports(label, example("cbad"), example("acbd"))
        self.assertEqual(a["failed"], b["failed"])
        self.assertEqual(score.compare(a, b)["changes"], [])
        self.assertEqual(score.compare(a, b)["regressions"], [])
        diff = order_diff.change(a["cases"][0], b["cases"][0], label)
        self.assertEqual((diff["statusBefore"], diff["statusAfter"]), ("fail", "fail"))
        self.assertEqual((diff["fixed"], diff["remaining"], diff["new"]), (1, 1, 0))
        self.assertEqual(len(diff["removedErrors"]), 1)

    def test_review_membership_changes_even_if_pending_count_does_not(self):
        label = dict(review=[["b", "c"]])
        a, b = reports(label, example("abcd"), example("ad", review=["cb"]))
        self.assertFalse(score.compare(a, b)["changes"][0]["moreReview"])
        diff = order_diff.change(a["cases"][0], b["cases"][0], label)
        self.assertTrue(diff["heldAdded"] and diff["partitionChanged"])
        self.assertFalse(diff["heldRemoved"])

    def test_same_error_count_can_hide_new_inversion(self):
        label = dict(before=[["a", "b"], ["b", "c"]])
        a, b = reports(label, example("bacd"), example("acbd"))
        self.assertEqual(score.compare(a, b)["changes"], [])
        self.assertEqual(score.compare(a, b)["regressions"], [])
        diff = order_diff.change(a["cases"][0], b["cases"][0], label)
        self.assertEqual((diff["fixed"], diff["remaining"], diff["new"]), (1, 0, 1))
        self.assertEqual(len(diff["addedErrors"]), 1)

    def test_unordered_review_and_partial_order(self):
        label = dict(before=[["b", "a"], ["d", "a"]])
        a, b = reports(label, example("ab", review=["cd"]), example("ba", review=["dc"]))
        diff = order_diff.change(a["cases"][0], b["cases"][0], label)
        self.assertFalse(diff["partitionChanged"])
        self.assertEqual(diff["after"]["held"], 1)
        self.assertEqual(diff["fixed"], 1)

    def test_pausing_instead_of_fixing_does_not_count(self):
        label = dict(before=[["b", "a"]])
        a, b = reports(label, example("abcd"), example("ad", review=["bc"]))
        diff = order_diff.change(a["cases"][0], b["cases"][0], label)
        self.assertTrue(diff["partitionChanged"])
        self.assertEqual(diff["fixed"], 0)
        self.assertEqual(diff["after"]["held"], 1)
