import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import director
import shuffle

ENTRY = Path(__file__).with_name("polarity.py")


class Polarity(unittest.TestCase):
    def test_pending_does_not_count_as_reordering(self):
        from polarity_probe import order_delta
        for result, comparable, changed in [(["c"], False, False),
                                            (["b", "c"], True, False),
                                            (["c", "b"], True, True)]:
            delta = order_delta(["a", "b", "c"], result)
            self.assertTrue(delta["listChanged"])
            self.assertEqual(delta["comparable"], comparable)
            self.assertEqual(delta["reordered"], changed)

    def test_probe_counts_partial_and_unrelated_reviews_separately(self):
        from polarity_probe import measure
        for review, miss, false_alarm in [([], 1, 0), ([["extra"]], 1, 0),
                                          ([["x"], ["y"]], 1, 1), ([["x", "y"]], 0, 1)]:
            counts = measure([("conflict", review), ("control", review)])
            self.assertEqual((counts["miss"], counts["falseAlarm"]), (miss, false_alarm))
            self.assertEqual(counts["pending"], 2 if review else 0)

    def test_no_changes_on_public_originals_and_permutations(self):
        from polarity_probe import compare_public
        counts = compare_public()
        for name, total in (("originals", 10), ("variants", 200)):
            self.assertEqual(counts[name]["rows"], total)
            self.assertEqual(counts[name]["changedVsGuarded"], 0)

    def test_paired_probe_keeps_unrelated_text_and_reverses_only_input(self):
        from polarity_probe import compare_pairs
        report = compare_pairs()
        runs = report["runs"]
        self.assertEqual(len(runs), 56)
        for left, right in zip(runs[::2], runs[1::2]):
            self.assertEqual(left["segments"], list(reversed(right["segments"])))
            for name in (*shuffle.METHODS, "polarity"):
                for row in (left, right):
                    self.assertIn("extra", row["plans"][name]["order"])
                self.assertEqual(shuffle.statuses(left["plans"][name]), shuffle.statuses(right["plans"][name]))
        for method in shuffle.METHODS:
            self.assertEqual(report["counts"][method]["miss"], 28)
        self.assertLessEqual(report["counts"]["polarity"]["miss"], 4)
        self.assertLessEqual(report["counts"]["polarity"]["falseAlarm"], 2)

    def test_opposites_pause_only_matching_claims(self):
        from polarity import decide
        for first, second in [
            ("本届冬令营允许旁听。", "本届冬令营不允许旁听。"),
            ("这门课可以补考。", "这门课不能补考。"),
            ("录取名单有我的名字。", "录取名单没有我的名字。"),
            ("她通过了资格复核。", "她没通过资格复核。"),
            ("校外报名需要盖章。", "校外报名无需盖章。"),
            ("报名成功后，可以换组。", "报名成功后，不可以换组！"),
        ]:
            for left, right in ((first, second), (second, first)):
                row = {"z": left, "unused": "试音，重新开始。", "keep": "带好证件。", "a": right}
                with self.subTest(left=left):
                    frozen = shuffle.decide(row, "")
                    for method in shuffle.METHODS:
                        self.assertEqual(frozen[method]["order"], ["z", "keep", "a"])
                    self.assertEqual(decide(row, ""), dict(order=["keep"], drop=["unused"], review=[["z", "a"]]))

    def test_no_new_pause_for_scope_or_question(self):
        from polarity import decide
        for first, second in [
            ("自习室允许喝水。", "阅览室不允许喝水。"),
            ("今年接受报名。", "去年不接受报名。"),
            ("周日可以借书。", "周日不可以还书。"),
            ("提交后，可以修改。", "提交前，不可以修改。"),
            ("如果可以延期，就发邮件。", "如果不可以延期，就发邮件。"),
            ("允许改签。", "不允许改签？"),
            ("那天可以退票么", "那天不可以退票么"),
            ("校方说允许改签。", "校方说不允许改签。"),
            ("这份证明有效吗", "这份证明没有效吗"),
            ("有人说允许拍照。", "有人说禁止拍照。"),
            ("“可以带笔记”", "“不可以带笔记”"),
            ("我不需要请假。", "我并非不需要请假。"),
            ("可能需要排队。", "可能不需要排队。"),
            ("我们需要提交材料。", "我们需要提交材料！"),
        ]:
            row = {"one": first, "two": second}
            with self.subTest(first=first):
                self.assertEqual(decide(row, ""), shuffle.decide(row, "")["guarded"])

    def test_first_person_scope_depends_on_explicit_speaker_evidence(self):
        from polarity import decide
        row = {"z": "我拿到了通知。", "p": "我没拿到通知。"}
        self.assertEqual(decide(row, "两位学员分别讲述各自的经历。")["order"], ["z", "p"])
        for brief in ("同一人的两次录音。", "给两位学员分别讲讲我的经历。", ""):
            self.assertEqual(decide(row, brief)["review"], [["z", "p"]])

    def test_preserve_other_reviews_and_link_discarded_retake(self):
        from polarity import decide
        data = {"f": "第一步，允许携带纸质笔记。", "m": "一共十人。", "k": "先看规则。",
                "b": "第一步，允许携带纸质笔记。", "n": "一共五人。",
                "v": "第一步，禁止携带纸质笔记。", "x": "补充第一步，确认场次。"}
        self.assertEqual(shuffle.decide(data, "")["guarded"]["drop"], ["b"])
        self.assertEqual(decide(data, ""), dict(order=["k", "x"], drop=[],
                                                 review=[["m", "n"], ["f", "b", "v"]]))

    def test_disjoint_scopes_do_not_merge(self):
        from polarity import decide
        row = {"v": "甲班需要签到。", "q": "乙班需要签到。",
               "j": "乙班不需要签到。", "a": "甲班不需要签到。", "t": "按时上课。"}
        plan = decide(row, "")
        director.validate(plan, row)
        self.assertEqual(plan["order"], ["t"])
        self.assertCountEqual(plan["review"], [["v", "a"], ["q", "j"]])

    def test_cli_four_fields_and_atomic_rejection(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "inputs.jsonl"
            row = dict(id="case-A", brief="", segments=[["y", "校赛接受个人报名。"],
                                                        ["s", "校赛不接受个人报名。"]])

            def invoke(rows):
                path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf8")
                return subprocess.run([sys.executable, "-B", ENTRY, "--inputs", path],
                                      capture_output=True, timeout=5)

            result = invoke([row, row | {"id": "other"}])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual([json.loads(line) for line in result.stdout.splitlines()],
                             [dict(id=key, order=[], drop=[], review=[["y", "s"]])
                              for key in ("case-A", "other")])
            for bad in ([row, row], [row, dict(id="x", brief="", segments=[["q", "1"], ["q", "2"]])], []):
                result = invoke(bad)
                self.assertEqual((result.returncode, result.stdout), (2, b""))
