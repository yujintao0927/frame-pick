import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import score
import semantic


class PairedReplay(unittest.TestCase):
    def test_holding_an_endpoint_cannot_count_as_reordering(self):
        label = dict(id="row", before=[["a", "b"], ["b", "c"], ["a", "c"], ["c", "d"]])
        row = dict(order=["c", "a"], drop=["d"], review=[["b"]])
        case, _ = score.evaluate(dict.fromkeys("abcd"), label, {}, row)
        self.assertEqual(semantic.pair_counts(case, label),
                         dict(forward=0, inverted=1, held=2, missing=1))

    def test_hold_is_not_deletion_or_inversion(self):
        label = dict(id="item", keep=["a", "b"], before=[["a", "b"]])
        source = {"a": "first", "b": "second"}
        for order, drop, review, reasons in [
            (["b"], ["a"], [], {"keepDropped"}),
            (["b"], [], [["a"]], {"keepHeld", "extraReview"}),
            (["b", "a"], [], [], {"orderInverted"}),
        ]:
            row = dict(order=order, drop=drop, review=review)
            case, _ = score.evaluate(source, label, {}, row)
            self.assertEqual(case["status"], "fail")
            flags = semantic.diagnosis(case, label)
            self.assertEqual({k for k, v in flags.items() if v}, reasons)

    def test_conflict_held_with_reversed_context_still_fails(self):
        label = dict(id="item", keep=["a", "d"], before=[["a", "d"]], review=[["b", "c"]])
        for review, missed in [([["c", "b"]], False), ([["b"], ["c"]], True)]:
            row = dict(order=["d", "a"], drop=[], review=review)
            case, _ = score.evaluate(dict.fromkeys("abcd"), label, {}, row)
            self.assertEqual(case["status"], "fail")
            flags = semantic.diagnosis(case, label)
            self.assertEqual(flags["missedConflict"], missed)
            self.assertFalse(flags["extraReview"])

    def test_group_collapses_legal_retake_but_rejects_double_selection(self):
        variants = [dict(id="1", roles=list("abcd")), dict(id="2", roles=list("wxyz"))]
        groups = [dict(slice="retake", variants=variants)]
        inputs = {v["id"]: dict(segments=[[k, k] for k in v["roles"]]) for v in variants}
        labels = {v["id"]: dict(id=v["id"], oneOf=[v["roles"][1:3]]) for v in variants}
        rows = {"1": dict(order=list("abd"), drop=["c"], review=[]),
                "2": dict(order=list("wyz"), drop=["x"], review=[])}
        report = score.report(inputs, labels, {}, rows)
        group, = semantic.grouped(report, labels, groups)
        self.assertTrue(group["legalSwitch"] and group["met"])
        self.assertFalse(group["split"] or group["orderChanged"])
        rows["2"].update(order=list("wxyz"), drop=[])
        group, = semantic.grouped(score.report(inputs, labels, {}, rows), labels, groups)
        self.assertTrue(group["split"] and group["orderChanged"])
        self.assertFalse(group["met"] or group["legalSwitch"])

    def test_group_compares_all_variants(self):
        roles = [list("abcd"), list("wxyz"), list("qrst")]
        variants = [dict(id=str(i), roles=role) for i, role in enumerate(roles, 1)]
        groups = [dict(slice="triple", variants=variants)]
        inputs = {v["id"]: dict(segments=[[k, k] for k in v["roles"]]) for v in variants}
        labels = {v["id"]: dict(id=v["id"], oneOf=[v["roles"][1:3]]) for v in variants}
        rows = {"1": dict(order=["a", "b", "d"], drop=["c"], review=[]),
                "2": dict(order=["w", "y", "z"], drop=["x"], review=[]),
                "3": dict(order=["q", "t", "s"], drop=["r"], review=[])}
        group, = semantic.grouped(score.report(inputs, labels, {}, rows), labels, groups)
        self.assertTrue(group["orderChanged"] and group["legalSwitch"])
        self.assertTrue(group["met"])

    def test_missing_or_duplicate_variant_invalidates_replay(self):
        inputs = {"i": dict(segments=[["a", "text"]])}
        plan = dict(id="i", input=["a"], B1={}, guarded={})
        for plans in ([], [plan, plan], [dict(plan, input=["b"])]):
            with self.assertRaises(ValueError):
                semantic.expand(inputs, {"i": {}}, {}, plans, "sealed")

    def test_seal_checked_before_generation(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "generation").mkdir()
            (root / "generation/inputs.jsonl").write_bytes(b"changed")
            meta = dict(scorerSHA256=hashlib.sha256(Path(score.__file__).read_bytes()).hexdigest(),
                        files={"generation/inputs.jsonl": hashlib.sha256(b"original").hexdigest()})
            manifest = json.dumps(meta).encode()
            (root / "freeze.json").write_bytes(manifest)
            with self.assertRaisesRegex(ValueError, "freeze digest"):
                semantic.verify(root, "wrong")
            with self.assertRaisesRegex(ValueError, "frozen file"):
                semantic.verify(root, hashlib.sha256(manifest).hexdigest())
