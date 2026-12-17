import itertools
import json
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import director
import polarity
import shuffle

ENTRY = Path(__file__).with_name("sequence.py")


class Sequence(unittest.TestCase):
    def test_order_accounting_separates_incomparable_and_unresolved(self):
        from sequence_probe import observe
        audit = dict(before=["p", "x", "q"], plan=dict(order=["q", "x", "p"]),
                     uncertain=[dict(pair=["x", "q"], reason="unknown")])
        counts = observe(audit, [("q", "p"), ("p", "x"), ("absent", "q")])
        self.assertEqual(counts["fixed"], 1)
        self.assertEqual(counts["introduced"], 1)
        self.assertEqual(counts["absent"], 1)
        self.assertEqual(counts["uncertainPairs"], 1)
        self.assertEqual(counts["unconstrainedFlips"], 1)

    def test_public_and_development_reports(self):
        from sequence_probe import experiment
        report = experiment()
        for base in ("B1", "guarded", "polarity"):
            totals = report[base]
            self.assertEqual(totals["originals"]["rows"], 10)
            self.assertEqual(totals["variants"]["rows"], 200)
            self.assertEqual(totals["originals"]["changedRows"], 0)
            checks = totals["synthetic"]
            self.assertGreater(checks["fixed"], 0)
            self.assertGreater(checks["uncertainPairs"], 0)
            self.assertEqual(checks["introduced"], 0)
            self.assertEqual(checks["unconstrainedFlips"], 0)

    def test_positive_and_reversed_pairs(self):
        from sequence import decide
        for brief, first, second in [
            ("先讲交通，再讲预算。", "交通靠地铁。", "预算要留余量。"),
            ("先说有经验，再说没有经验。", "如果有经验，就讲项目。", "如果没有经验，就讲练习。"),
            ("", "有人认为，练一次就够。", "我并不认同，需要多练。"),
            ("", "第二步，上传材料。", "补充第二步，用原件。"),
            ("", "第三步，确认日期。", "补充一下第三步，要看年份。"),
            ("", "第四步，确认日期。", "第四步的补充，找人复核。"),
            ("", "我建议先试用。", "这条建议仅适用于新人。"),
            ("", "如果已经领票，请进场。", "否则，请先领票。"),
            ("", "我准备了资料袋。", "刚才提到的“资料袋”，记得封口。"),
            ("", "车费可以报销。", "刚才说的车费，记得留发票。"),
            ("", "活动地点在南门。", "更正一下，不是南门，是北门。"),
            ("", "总共是两张。", "刚才数字说错了，实际是五张。"),
        ]:
            for keys in (("a", "z"), ("right", "left")):
                row = dict(zip(keys, (first, second)))
                for data in (row, dict(reversed(row.items()))):
                    with self.subTest(data=data):
                        # B1 already drops the superseded quantity in forward order.
                        base = shuffle.decide(data, brief)["B1"]
                        expected = [k for k in keys if k in base["order"]]
                        self.assertEqual(decide(data, brief), base | {"order": expected})

    def test_unproved_order_is_never_guessed(self):
        from sequence import inspect_order
        for brief, texts in [
            ("", ["我不同意，要看场合。", "有人说要早起。", "有人说要晚睡。"]),
            ("", ["这条建议有例外。", "今天谈复习。"]),
            ("", ["否则，要重考。", "如果缺勤就扣分。", "如果迟到就登记。"]),
            ("", ["刚才数字说错了，实际是三份。", "合计是三人。"]),
            ("", ["我不同意延期。", "有人说早读有用。"]),
            ("保留问答。", ["第二步是不是付款？", "第一步是不是注册？"]),
            ("", ["第二步是不是付款", "第一步是不是注册"]),
            ("", ["刚才提到的“名单”。", "检查名单。", "更新名单。"]),
            ("", ["更正一下，不是南门，是北门。", "地点不在南门。"]),
            ("先讲申请再讲预算。", ["预算充足。", "申请地址。", "申请时间。"]),
            ("不要先讲工资再讲福利。", ["福利有年假。", "工资按月发。"]),
            ("不同主题，保留各自的过程。", ["否则要买补票。", "如果报名就发短信。"]),
            ("两条建议分别讲。", ["这条建议只适用于远程工作。", "我建议提前备份。"]),
            ("", ["否则要走小路。", "如果有车，能提前走吗？"]),
        ]:
            row = {str(i): t for i, t in enumerate(texts)}
            report = inspect_order(row, brief)
            with self.subTest(texts=texts):
                self.assertEqual(report["plan"]["order"], list(row))
                self.assertFalse(report["edges"])
                self.assertTrue(report["uncertain"])

    def test_conflicting_brief_and_lock(self):
        from sequence import inspect_order
        data = {"q": "有人说，先投简历。", "r": "我不同意，先选岗位。"}
        cycle = inspect_order(data, "先反驳，再引述。")
        self.assertEqual(cycle["plan"]["order"], ["q", "r"])
        self.assertEqual(cycle["uncertain"][0]["reason"], "cycle")
        steps = {"a": "补充第一步，领取手环。", "b": "第一步，去门口。"}
        self.assertEqual(inspect_order(steps, "先讲补充再讲第一步。")["uncertain"][0]["reason"], "cycle")
        self.assertEqual(inspect_order(data, "先反驳后引述。")["uncertain"][0]["reason"], "cycle")
        self.assertEqual(inspect_order(data, "先展示反驳，再展示引述。")["uncertain"][0]["reason"], "cycle")
        rev = dict(reversed(data.items()))
        for brief in ("只删口误。", "不要重排。", "保持原顺序。", "保持顺序。"):
            locked = inspect_order(rev, brief)
            self.assertEqual(locked["plan"]["order"], list(rev))
            self.assertTrue(locked["locked"])

    def test_explicit_descending_steps_and_supplement(self):
        from sequence import decide
        data = {"x": "第一步，领表。", "y": "补充第二步，签两次。", "z": "第二步，签字。"}
        self.assertEqual(decide(data, "按步骤倒序复盘。")["order"], ["z", "y", "x"])
        self.assertEqual(decide(data, "不要按步骤倒序复盘。")["order"], ["x", "z", "y"])

    def test_embedded_question_is_part_of_an_instruction(self):
        from sequence import decide
        data = {"b": "第二步，确认是否到货。", "a": "第一步，查询单号。"}
        self.assertEqual(decide(data, "")["order"], ["a", "b"])

    def test_explicit_opening_and_closing_with_unordered_middle(self):
        from sequence import inspect_order
        data = {"c": "总结一下，要看原文。", "m": "举个例子。", "n": "可能有例外。", "q": "怎么查？"}
        report = inspect_order(data, "先提问，再展开，最后总结。")
        self.assertEqual(report["plan"]["order"], ["q", "m", "n", "c"])
        self.assertEqual(report["uncertain"], [dict(pair=["m", "n"], reason="unknown")])

    def test_unknown_barrier_and_safe_local_swap(self):
        from sequence import inspect_order
        texts = {"r": "我不赞成，应该先练习。", "q": "有人说，背完就行。", "x": "欢迎回来。"}
        for order, expected in [("rxq", "rxq"), ("rqx", "qrx"), ("xrq", "xqr")]:
            row = {k: texts[k] for k in order}
            result = inspect_order(row, "")
            self.assertEqual(result["plan"]["order"], list(expected))
            self.assertEqual(any(u["reason"] == "blocked" for u in result["uncertain"]), order == "rxq")

    def test_every_permutation_of_chain_with_multiple_valid_orders(self):
        from sequence import inspect_order
        segments = {"a": "第一步，建档。", "b": "补充第一步，留存副本。",
                    "c": "补充第一步，核对电话。", "d": "第二步，提交。"}
        for ids in itertools.permutations(segments):
            data = {k: segments[k] for k in ids}
            report = inspect_order(data, "")
            self.assertEqual(report["plan"]["order"], ["a", *[i for i in ids if i in "bc"], "d"])
            self.assertEqual([set(u["pair"]) for u in report["uncertain"]], [{"b", "c"}])

    def test_all_frozen_selectors_and_custom_plan(self):
        from sequence import inspect_order, recover
        row = {"s": "试音，重新开始。", "b": "第二步，提交。", "a": "第一步，确认。",
               "x": "我收到了三张。", "y": "我收到了五张。", "z": "校赛接受报名。", "w": "校赛不接受报名。"}
        frozen = shuffle.decide(row, "")
        frozen["polarity"] = polarity.decide(row, "")
        for method in ("B1", "guarded", "polarity"):
            base = frozen[method]
            original = deepcopy(base)
            result = recover(row, "", base)
            self.assertEqual(result, inspect_order(row, "", method))
            self.assertEqual(base, original)
            self.assertEqual(result["plan"], base | {"order": ["a", "b"] + base["order"][2:]})
            director.validate(result["plan"], row)
        with self.assertRaises(ValueError):
            recover(row, "", base | {"order": ["b"]})

    def test_cli_and_audit_match(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "in.jsonl"
            row = dict(id="new", brief="先讲前提，再讲结论。", segments=[["r", "因此，需要备份。"], ["p", "前提是联网。"]])
            path.write_text(json.dumps(row), encoding="utf8")
            cmd = [sys.executable, "-B", ENTRY, "--inputs", path, "--base", "B1"]
            plain = subprocess.run(cmd, capture_output=True)
            self.assertEqual(plain.returncode, 0, plain.stderr)
            audit = json.loads(subprocess.check_output(cmd + ["--audit"]))
            self.assertEqual(json.loads(plain.stdout), dict(id="new", **audit["plan"]))
            self.assertEqual(audit["before"], ["r", "p"])
            self.assertEqual(audit["plan"]["order"], ["p", "r"])
            path.write_text(json.dumps(row) + "\n{}", encoding="utf8")
            bad = subprocess.run(cmd, capture_output=True)
            self.assertEqual((bad.returncode, bad.stdout), (2, b""))

    def test_every_four_node_graph_freezes_unknown_and_cyclic_pairs(self):
        from sequence import resolve
        keys = "vbac"
        pairs = list(itertools.permutations(keys, 2))
        for mask in range(1 << len(pairs)):
            edges = [(a, b, "test") for i, (a, b) in enumerate(pairs) if mask & (1 << i)]
            result, uncertain = resolve(keys, edges, False)
            self.assertCountEqual(result, keys)
            for item in uncertain:
                a, b = item["pair"]
                self.assertLess(result.index(a), result.index(b))
            for a, b, _ in edges:
                if result.index(a) > result.index(b):
                    self.assertIn([b, a], [item["pair"] for item in uncertain])
