import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import score

ROOT = score.ROOT
INPUT = score.read(ROOT / "inputs.jsonl")
LABEL = score.read(ROOT / "labels.jsonl")
RISK = score.read(ROOT / "risks.jsonl")
GOOD = score.read(ROOT / "tests/good.jsonl")


def case(key, **changes):
    return score.evaluate(dict(INPUT[key]["segments"]), LABEL[key], RISK.get(key, {}),
                          GOOD[key] | changes)[0]


class Scoring(unittest.TestCase):
    def reject(self, key, code, **changes):
        result = case(key, **changes)
        self.assertIn(code, [e["type"] for e in result["errors"]], result)

    def test_reference(self):
        r = score.report(INPUT, LABEL, RISK, GOOD)
        self.assertEqual((r["passed"], r["pending"], r["failed"]), (5, 5, 0))
        self.assertEqual(r["metrics"]["before"], [7, 7])
        self.assertEqual(r["metrics"]["review_recall"], [1, 1])
        for key in ["E03", "E05", "E06", "E07", "E10"]:
            self.assertEqual(case(key)["status"], "pending")

    def test_other_take(self):
        self.assertEqual(case("E01", order=list("ajfdhi"), drop=list("bceg"))["status"], "pass")

    def test_sequence(self):
        self.reject("E01", "between", order=list("agjdhi"))
        self.reject("E01", "order", order=list("ajgdih"))
        self.reject("E01", "supplement_deleted", order=list("ajghi"), drop=list("bcefd"))
        self.reject("E01", "duplicate_take", order=list("ajfgdhi"), drop=list("bce"))
        self.reject("E09", "duplicate", order=["a", "a"])

    def test_conflict(self):
        self.reject("E03", "unresolved_conflict", order=["a"], drop=["b"], review=[])
        self.reject("E03", "unresolved_conflict", review=[["a"], ["b"]])
        self.reject("E04", "unexpected_review", order=[], drop=[], review=[["a", "b"]])

    def test_facts(self):
        self.reject("E04", "fact_reversal", order=["a"], drop=["b"])
        self.reject("E04", "fact_reversal", texts={"b": "刚才数字说错了，实际是十五份。"})
        self.reject("E02", "negation_deleted", texts={"a": "我建议裸辞"})
        self.reject("E08", "attribution_deleted", texts={"a": "简历一定要一页。"})
        self.reject("E08", "negation_deleted", texts={"b": "我同意，这要看岗位要求。"})

    def test_context(self):
        for text in ["我没有说不建议裸辞。", "我不推荐直接辞职。"]:
            self.assertEqual(case("E02", texts={"a": text})["status"], "pending")
        self.assertEqual(case("E06", visual="箭头")["status"], "pending")

    def test_invalid(self):
        self.reject("E09", "unassigned", drop=[])
        self.reject("E09", "partition_overlap", drop=["a", "b"])
        self.reject("E09", "unknown_segment", order=["a", "x"])
        self.reject("E09", "unknown_fields", text={"a": "x"})
        for change in [dict(order="a"), dict(review=[[]]), dict(texts={"b": "x"}),
                       dict(texts={"a": ""}), dict(drop=None)]:
            self.reject("E09", "invalid_format", **change)

    def test_missing(self):
        r = score.report(INPUT, LABEL, RISK, {})
        self.assertEqual(r["errors"]["missing_prediction"], 10)
        self.assertEqual(r["metrics"]["before"], [0, 7])
        with self.assertRaises(ValueError):
            score.report(INPUT, LABEL, RISK, GOOD | {"other": {}})

    def test_edge(self):
        inputs = score.read(ROOT / "edge/inputs.jsonl")
        labels = score.read(ROOT / "edge/labels.jsonl")
        for order in ["abcd", "acbd"]:
            rows = score.baseline(inputs)
            rows["R01"]["order"] = list(order)
            rows["R02"].update(order=["a", "d"], review=[["c", "b"]])
            rows["R03"]["order"] = ["b", "a"]
            r = score.report(inputs, labels, {}, rows)
            self.assertEqual((r["passed"], r["pending"]), (4, 1))
            self.assertEqual(r["metrics"]["oneOf"], [0, 0])

    def test_compare(self):
        old = score.report(INPUT, LABEL, RISK, GOOD)
        changed = GOOD | {"E02": GOOD["E02"] | {"texts": {"a": "我不推荐裸辞。"}}}
        new = score.report(INPUT, LABEL, RISK, changed)
        self.assertEqual(score.compare(old, new)["regressions"], ["E02"])
        self.assertEqual(score.compare(new, old)["regressions"], [])

    def test_annotation_integrity(self):
        for folder in (ROOT, ROOT / "edge"):
            inputs = score.read(folder / "inputs.jsonl")
            labels = score.read(folder / "labels.jsonl")
            self.assertEqual(inputs.keys(), labels.keys())
            for key, row in inputs.items():
                source = dict(row["segments"])
                self.assertEqual(len(source), len(row["segments"]))
                label = labels[key]
                members = label.get("keep", []) + label.get("drop", [])
                for group in label.get("review", []) + label.get("oneOf", []):
                    members.extend(group)
                self.assertCountEqual(source.keys(), members)
                for anchor in label.get("preserve", []):
                    self.assertTrue(any(anchor in text for text in source.values()))
                for a, b in label.get("before", []):
                    self.assertTrue({a, b} <= source.keys() and a != b)
                for a, group, b in label.get("between", []):
                    self.assertIn(group, label["oneOf"])
                    self.assertTrue({a, b} <= source.keys())

    def test_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rows"
            for data in ['{"id":"x","id":"y"}', '{"id":"x"}\n{"id":"x"}',
                         '{"id":"x","v":NaN}', '[]', '{']:
                path.write_text(data, encoding="utf8")
                with self.assertRaises(ValueError):
                    score.read(path)

    def test_cli(self):
        for args, code in [(["--b0", "--strict"], 1),
                           ([str(ROOT / "tests/good.jsonl"), "--strict"], 0),
                           (["--b0", "--edge"], 0), (["--b0", "--out", str(ROOT / "inputs.jsonl")], 2)]:
            result = subprocess.run([sys.executable, str(ROOT / "score.py"), *args], capture_output=True)
            self.assertEqual(result.returncode, code, result.stderr)
            if code == 1:
                self.assertEqual(json.loads(result.stdout)["failed"], 5)
