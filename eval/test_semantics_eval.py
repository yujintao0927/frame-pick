import hashlib
import json
import tempfile
import unittest
from pathlib import Path

import semantics_eval as ev
import score


def frozen_fixture(root):
    (root / "inputs.jsonl").write_text(
        '{"id":"S01","brief":"保留两句。","segments":[["a","甲"],["b","乙"]]}\n',
        encoding="utf8")
    (root / "labels.jsonl").write_text(
        '{"id":"S01","keep":["a","b"],"before":[["a","b"]]}\n', encoding="utf8")
    (root / "risks.jsonl").write_text('{"id":"S01"}\n', encoding="utf8")
    (root / "criteria.json").write_text(json.dumps(dict(
        protocol=ev.PROTOCOL, cases={"S01": {"category": "双选", "both": ["a", "b"]}})),
        encoding="utf8")
    (root / "criteria.md").write_text("# criteria\n", encoding="utf8")
    manifest = dict(
        protocol=ev.PROTOCOL,
        scorerSHA256=hashlib.sha256(Path(score.__file__).read_bytes()).hexdigest(),
        files={name: hashlib.sha256((root / name).read_bytes()).hexdigest()
               for name in ev.FREEZE_FILES})
    raw = json.dumps(manifest).encode()
    (root / "freeze.json").write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def score_reports(label, *plans):
    inputs = {"x": dict(segments=[[k, k] for k in "abcd"])}
    labels = {"x": dict(label, id="x")}
    return [score.report(inputs, labels, {}, {"x": plan}) for plan in plans]


def plan(order, drop="", review=()):
    return dict(id="x", order=list(order), drop=list(drop),
                review=[list(group) for group in review])


class FreezeVerification(unittest.TestCase):
    def test_main_replay_with_only_a_temporary_synthetic_fixture(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            frozen_fixture(root)
            (root / "generation").mkdir()
            hold = root / "sealed"
            hold.mkdir()
            (root / "inputs.jsonl").rename(root / "generation/inputs.jsonl")
            for name in ("labels.jsonl", "risks.jsonl"):
                (root / name).rename(hold / name)
            (hold / "groups.json").write_text(json.dumps([
                dict(slice="fixture", variants=[dict(id="S01", roles=["a", "b"])])]))
            (hold / "protocol.md").write_text("fixture")
            (root / "check.py").write_text("raise AssertionError")
            files = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in root.rglob("*") if p.is_file() and p.name != "freeze.json"}
            manifest = json.dumps(dict(files=files, scorerSHA256=hashlib.sha256(
                Path(score.__file__).read_bytes()).hexdigest())).encode()
            (root / "freeze.json").write_bytes(manifest)
            with self.assertRaisesRegex(ValueError, "freeze digest"):
                ev.sealed_suite(root, "0" * 64)
            suite = ev.sealed_suite(root, hashlib.sha256(manifest).hexdigest())
            self.assertEqual(suite["groups"][0]["slice"], "fixture")
            self.assertEqual(suite["input_bytes"], (root / "generation/inputs.jsonl").read_bytes())
            self.assertEqual(suite["cases"], {})

    def test_freeze_digest_scorer_and_file_integrity(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            digest = frozen_fixture(root)
            ev.verify(root, digest)
            with self.assertRaisesRegex(ValueError, "freeze digest"):
                ev.verify(root, "0" * 64)
            manifest = json.loads((root / "freeze.json").read_text(encoding="utf8"))
            manifest["scorerSHA256"] = "0" * 64
            (root / "freeze.json").write_text(json.dumps(manifest), encoding="utf8")
            raw = (root / "freeze.json").read_bytes()
            with self.assertRaisesRegex(ValueError, "scorer mismatch"):
                ev.verify(root, hashlib.sha256(raw).hexdigest())
            manifest["scorerSHA256"] = hashlib.sha256(
                Path(score.__file__).read_bytes()).hexdigest()
            (root / "freeze.json").write_text(json.dumps(manifest), encoding="utf8")
            digest = hashlib.sha256((root / "freeze.json").read_bytes()).hexdigest()
            (root / "inputs.jsonl").write_text("changed\n", encoding="utf8")
            with self.assertRaisesRegex(ValueError, "frozen file mismatch"):
                ev.verify(root, digest)

    def test_suite_rejects_inconsistent_ids_and_criteria(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            frozen_fixture(root)
            suite = ev.load_suite(root)
            self.assertEqual(set(suite["inputs"]), {"S01"})
            criteria = json.loads((root / "criteria.json").read_text(encoding="utf8"))
            criteria["cases"]["S01"]["questionId"] = "missing"
            (root / "criteria.json").write_text(json.dumps(criteria), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "question"):
                ev.load_suite(root)


class FeatureAndDeltaMetrics(unittest.TestCase):
    def test_wrong_side_distinguishes_missed_review_and_legal_take(self):
        label = dict(keep=["a", "b"], review=[["c", "d"]])
        reports = score_reports(label, plan("ac", "bd"), plan("abcd"), plan("a", review=["b", "cd"]))
        rows = [ev.feature_row(r["cases"][0], label, dict(both=["a", "b"])) for r in reports]
        self.assertEqual([r["wrongSide"] for r in rows], [2, 0, 0])
        self.assertEqual([r["missedReviewGroups"] for r in rows], [1, 1, 0])
        self.assertEqual([r["keepDropped"] for r in rows], [1, 0, 0])
        self.assertEqual([r["extraReviewSegments"] for r in rows], [0, 0, 1])
        label = dict(oneOf=[["a", "b"]], drop=["d"])
        report, = score_reports(label, plan("ac", "bd"))
        self.assertEqual(ev.feature_row(report["cases"][0], label, {})["wrongSide"], 0)

    def test_released_to_inverted_and_partial_between(self):
        label = dict(before=[["b", "a"]], between=[["a", ["b"], "c"], ["d", ["b"], "c"]])
        old, new = score_reports(label, plan("cd", review=["ab"]), plan("abcd"))
        diff = ev.compare_reports(old, new, {"x": label})
        self.assertEqual(diff["summary"]["new"], 1)
        self.assertEqual(diff["transitions"], {"held->inverted": 1})
        self.assertEqual(ev.feature_row(new["cases"][0], label, {})["betweenOk"], 1)

    def test_same_status_removed_error_is_counted_independently(self):
        label = dict(before=[["a", "b"], ["b", "c"]])
        old, new = score_reports(label, plan("cbad"), plan("acbd"))
        self.assertEqual(score.compare(old, new)["changes"], [])
        diff = ev.compare_reports(old, new, {"x": label})
        self.assertEqual(diff["summary"]["fixed"], 1)
        self.assertEqual(diff["summary"]["remaining"], 1)
        self.assertEqual(diff["summary"]["new"], 0)
        self.assertEqual(diff["summary"]["fixedSameStatusMissed"], 1)
        row = diff["deltas"][0]
        self.assertTrue(row["sameStatus"] and row["fixedSameStatusMissed"])
        self.assertEqual(len(row["removedErrors"]), 1)

    def test_new_inversion_hidden_by_error_types_is_counted(self):
        label = dict(before=[["a", "b"], ["b", "c"]])
        old, new = score_reports(label, plan("bacd"), plan("acbd"))
        self.assertEqual(score.compare(old, new)["changes"], [])
        diff = ev.compare_reports(old, new, {"x": label})
        self.assertEqual((diff["summary"]["fixed"], diff["summary"]["new"]), (1, 1))
        self.assertEqual(diff["summary"]["newErrorRowsHiddenByCompare"], 1)

    def test_features_measure_false_review_and_deletion_costs(self):
        label = dict(keep=["a"], drop=["b"], before=[["a", "c"]], review=[["d"]])
        meta = dict(category="挂起", both=["a"], qualifier=["a"], mustDrop=["b"])
        report = score.report(
            {"x": dict(segments=[[k, k] for k in "abcd"])},
            {"x": dict(label, id="x")}, {},
            {"x": plan("c", review=["a", "b", "d"])})
        row = ev.feature_row(report["cases"][0], label, meta)
        self.assertEqual(row["keepHeld"], 1)
        self.assertEqual(row["keepHeldRow"], 1)
        self.assertEqual(row["extraReviewSegments"], 2)
        self.assertEqual(row["reviewMatched"], 1)
        self.assertEqual(row["pairs"]["held"], 1)
        self.assertEqual(row["mustDropOk"], 0)
        self.assertEqual(row["bothOk"], 0)
        summary = ev.summarize(report, {"x": label}, {"x": meta})
        self.assertEqual(summary["overall"]["extraReviewSegments"], 2)
        self.assertEqual(summary["overall"]["keepHeld"], 1)
        self.assertEqual(summary["byCategory"]["挂起"]["n"], 1)

    def test_released_held_pair_and_review_loss_are_separate(self):
        label = dict(keep=["a", "b"], before=[["b", "a"]])
        old, new = score_reports(label, plan("ab"), plan("ba"))
        diff = ev.compare_reports(old, new, {"x": label})
        self.assertEqual(diff["summary"]["fixed"], 1)
        self.assertEqual(diff["summary"]["statusImproved"], 0)  # fail -> fail
        self.assertEqual(diff["summary"]["comparatorChanges"], 0)
        held, forward = score_reports(label, plan("", review=[["a", "b"]]), plan("ba"))
        row = ev.feature_row(held["cases"][0], label, {})
        self.assertEqual((row["keepHeld"], row["keepDropped"]), (2, 0))
        diff = ev.compare_reports(held, forward, {"x": label})
        self.assertEqual(diff["transitions"]["held->forward"], 1)
        self.assertEqual(diff["summary"]["releasedToForward"], 1)
        self.assertEqual(diff["summary"]["partitionChanged"], 1)
