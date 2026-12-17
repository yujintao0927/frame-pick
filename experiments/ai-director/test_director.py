import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from director import decode_ranked, project, read_inputs, rules, validate


class Decisions(unittest.TestCase):
    def plan(self, *texts, brief=""):
        data = dict(zip("xyzuvw", texts))
        result, _ = rules(data, brief)
        validate(result, data)
        return result

    def test_retake_and_supplement(self):
        result = self.plan("第三步，列出同学交了什么。", "第三步，把同学交的事情列出。",
                           "补充第三步，标明作者。")
        self.assertEqual(result["order"], ["x", "z"])

    def test_distinct_objects(self):
        result = self.plan("第三步，列出同学交的作业。", "第三步，把同学交的报告列出。")
        self.assertEqual(result["drop"], [])

    def test_scope(self):
        for word in ["不", "如果", "老师说", "两次", "除非", "仅限"]:
            a = "第一步，仔细检查所有资料。"
            self.assertEqual(self.plan(a, a.replace("仔细", word+"仔细"))["drop"], [])

    def test_conflict(self):
        result = self.plan("共投了十次。", "开场。", "共投了百次。")
        self.assertEqual(result, dict(order=["y"], review=[["x","z"]], drop=[]))
        self.assertEqual(self.plan("我支持降薪。", "我不支持降薪。")["review"], [["x","y"]])
        self.assertEqual(self.plan("去年三次。", "今年五次。")["review"], [])

    def test_correction(self):
        self.assertEqual(self.plan("合计是十人。", "刚才数字说错了，实际是五人。")["drop"], ["x"])
        self.assertFalse(self.plan("合计是十人。", "刚才数字说错了，实际是五天。")["drop"])

    def test_intent(self):
        self.assertFalse(self.plan("务必仔细检查……", "务必仔细检查文件。", brief="强调")["drop"])
        self.assertFalse(self.plan("有人说，重新来。")["drop"])
        self.assertEqual(self.plan("第一步，先打开邮箱。", "为什么？", brief="保留原顺序")["order"], ["x","y"])

    def test_chronology_and_bookends(self):
        self.assertEqual(self.plan("明年学习。", "前年毕业。", brief="按时间正序")["order"], ["y","x"])
        self.assertEqual(self.plan("感谢观看。", "案例。", "大家好。", brief="开头结尾")["order"], ["z","y","x"])

    def test_reject(self):
        for plan in [dict(order=["x", "x"], drop=[], review=[]),
                     dict(order=[], drop=["fake"], review=[]),
                     dict(order=["x"], drop=[], review=[[]]),
                     dict(order=["x"], drop=[], review=[], inUs=0)]:
            with self.assertRaises(ValueError):
                validate(plan, {"x":"原话"})
        with self.assertRaises(ValueError):
            decode_ranked(dict(x=1, y=1), dict(x="", y=""))

    def test_projection(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/"in"
            path.write_text(json.dumps(dict(id="sample", brief="", segments=[["x","原话"]])), encoding="utf8")
            rows = read_inputs(path)
            for digest, response, ok in [(rows["sample"][2], '{"x":1}', True),
                                         ("stale", '{"x":1}', False),
                                         (rows["sample"][2], '{"x":0,"x":1}', False)]:
                path.write_text(json.dumps(dict(id="sample", digest=digest, encoding="ranked",
                                                finish="stop", response=response)), encoding="utf8")
                result, errors = project(rows, "C1", path)
                self.assertEqual((bool(result), bool(errors)), (ok, not ok))
