"""Offline evidence checks. Use original public inputs and independent text variants."""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import director

ENTRY = Path(__file__).with_name("review.py")


def run(*args, stdin=None):
    proc = subprocess.run([sys.executable, ENTRY, *args], input=stdin, capture_output=True, timeout=5)
    return proc.returncode, proc.stdout.decode("utf8"), proc.stderr.decode("utf8")


def records(report):
    return {item["ref"]["segmentId"]: item for item in report["records"]}


class Review(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = director.read_inputs(director.INPUT)

    def test_kept_supplement_and_alternative(self):
        code, out, err = run("E01", "--json")
        self.assertEqual(code, 0, err)
        report, = json.loads(out)
        self.assertEqual(report["order"], list("ajgdhi"))
        data = records(report)
        self.assertEqual(data["d"]["rule"], "supplement")
        self.assertEqual(data["d"]["related"], ["g"])
        self.assertIn("个人贡献", data["d"]["text"])
        self.assertEqual(data["f"]["action"], "drop")
        self.assertEqual(data["f"]["rule"], "similar_to")
        self.assertEqual(data["f"]["related"], ["g"])
        self.assertIn("输入", data["f"]["reason"])
        self.assertIn("写清", data["f"]["reason"])
        self.assertEqual(data["g"]["action"], "keep")
        self.assertIn("f", data["g"]["related"])
        self.assertIn("音画", data["f"]["limit"])
        self.assertFalse(data["e"]["related"])
        for field in ("confidence", "startUs", "inUs", "outUs", "durationUs", "assetId"):
            self.assertNotIn('"' + field + '"', out)

    def test_negation_and_emphasis(self):
        code, out, err = run("E02", "--json")
        self.assertEqual(code, 0, err)
        report, = json.loads(out)
        data = records(report)
        self.assertEqual(report["order"], ["a", "b", "d"])
        self.assertEqual(data["a"]["text"], "我不建议裸辞。")
        self.assertIn("不建议", data["a"]["reason"])
        self.assertEqual(data["b"]["text"], "真的，不建议。")
        self.assertIn("不建议", data["b"]["reason"])
        self.assertIn("强调", data["b"]["reason"])
        self.assertIn("语气", data["b"]["limit"])
        self.assertEqual(data["c"]["rule"], "restart")
        self.assertNotIn("强调", data["d"]["reason"])

    def test_no_negation_from_inside_a_word(self):
        import review
        for phrase in ("我特别高兴。", "未来还有机会。", "请区别对待。"):
            with self.subTest(phrase=phrase):
                _, _, reason, limit = review.kept("x", {"x":phrase}, "", ["x"], {})
                self.assertNotIn("否定", reason + limit)
        report, = json.loads(run("E05", "--json")[1])
        self.assertNotIn("别惊讶", records(report)["a"]["reason"])

    def test_intermediate_duplicate_is_not_a_final_pick(self):
        import review
        parts = [["left", "第一步，登录你的邮箱……"], ["right", "第一步，登录你的邮箱……"],
                 ["full", "第一步，登录你的邮箱，选择文件。"]]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "inputs.jsonl"
            path.write_text(json.dumps(dict(id="chain", brief="", segments=parts)), encoding="utf8")
            report, = review.reports(director.read_inputs(path), ["chain"])
        self.assertEqual(report["order"], ["full"])
        data = records(report)
        self.assertEqual(data["right"]["related"], ["left"])
        self.assertEqual(data["left"]["related"], ["full"])
        self.assertNotIn("left 入选", data["right"]["reason"])
        self.assertIn("未入选", data["right"]["reason"])

    def test_pending_never_selects_a_version(self):
        code, out, err = run("E03", "--json")
        self.assertEqual(code, 3, err)
        report, = json.loads(out)
        self.assertEqual(report["status"], "needsReview")
        self.assertEqual((report["order"], report["drop"]), ([], []))
        self.assertEqual(report["review"], [["a", "b"]])
        self.assertEqual([r["text"] for r in report["records"]],
                         ["我一共投了十份。", "我一共投了十五份。"])
        self.assertTrue(all(r["action"] == "review" for r in report["records"]))
        code, text, _ = run("E01", "E02", "E03")
        self.assertEqual(code, 3)
        for part in ("我一共投了十份。", "我一共投了十五份。", "暂停", "个人贡献", "不建议"):
            self.assertIn(part, text)

    def test_lookup_reads_original_and_rejects_swapped_reference(self):
        report, = json.loads(run("E01", "--json")[1])
        ref = records(report)["f"]["ref"]
        code, out, err = run("--lookup", stdin=json.dumps(ref).encode())
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out), {"ref": ref, "text": "第二步，把自己做的事情写清楚。"})
        for stale in (ref | {"segmentId":"g"}, ref | {"inputDigest":"stale"}, {}):
            code, out, _ = run("--lookup", stdin=json.dumps(stale).encode())
            self.assertEqual((code, out), (2, ""))

    def test_replay_and_resolve_every_reference(self):
        import review
        with TemporaryDirectory() as folder:
            path = Path(folder) / "B1.jsonl"
            candidates, _ = director.project(self.rows, "B1")
            path.write_text("\n".join(map(json.dumps, reversed(candidates))), encoding="utf8")
            result = run("--decisions", path, "--json")
            self.assertEqual(result, run("--json"))
            self.assertEqual(result[0], 3)
            reports = json.loads(result[1])
            self.assertEqual(len(reports), len(self.rows))
            for report in reports:
                case = report["id"]
                originals, _, digest = self.rows[case]
                self.assertCountEqual([r["ref"]["segmentId"] for r in report["records"]], originals.keys())
                for key, record in records(report).items():
                    ref = record["ref"]
                    self.assertEqual((ref["inputId"], ref["inputDigest"], ref["segmentId"]),
                                     (case, digest, key))
                    self.assertEqual(review.resolve_ref(self.rows, ref), originals[key])
                    self.assertEqual(record["text"], originals[key])
                    self.assertTrue(set(record["related"]) <= originals.keys())
            ref = records(reports[0])["f"]["ref"]
            for change in (dict(inputId="E02"), dict(inputDigest="old"), dict(segmentId="other"),
                           dict(segmentId="g"), dict(segmentDigest="altered")):
                with self.assertRaises(ValueError):
                    review.resolve_ref(self.rows, ref | change)

    def test_reject_wrong_or_stale_evidence_without_partial_output(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "B1.jsonl"
            candidates, _ = director.project(self.rows, "B1")
            a, b, c = candidates[:3]
            meta = a["metadata"]
            for rows in ([a, a], [b], [a, dict(b, metadata=meta)],
                         [dict(a, metadata=dict(meta, inputDigest="old"))],
                         [dict(a, metadata=dict(meta, dropReasons={"f":"similar_to:d"}))],
                         [dict(a, order=list("ajfdhi"), drop=list("cbeg"))],
                         [dict(c, order=["a"], drop=["b"], review=[])]):
                with self.subTest(ids=[r["id"] for r in rows]):
                    path.write_text("\n".join(map(json.dumps, rows)), encoding="utf8")
                    key = "E03" if rows[0]["id"] == "E03" else "E01"
                    code, out, _ = run(key, "--decisions", path)
                    self.assertEqual((code, out), (2, ""))

    def test_changed_ids_order_and_unrelated_conflict(self):
        import review
        case = "fixture"
        pairs = [["extra","补充第三步，标明作者。"], ["first","第三步，把同学交的事情列出。"],
                 ["second","第三步，列出同学交了什么。"]]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "inputs.jsonl"
            def generate(segments, brief):
                path.write_text(json.dumps(dict(id=case, brief=brief, segments=segments)), encoding="utf8")
                return review.reports(director.read_inputs(path), [case])[0]
            first = generate(pairs, "按顺序说。")
            self.assertEqual(first["order"], ["first", "extra"])
            self.assertEqual(records(first)["second"]["related"], ["first"])
            self.assertEqual(records(first)["extra"]["related"], ["first"])
            other = generate(list(reversed(pairs)), "按顺序说。")
            self.assertEqual(other["order"], ["second", "extra"])
            self.assertEqual(records(other)["first"]["related"], ["second"])
            with self.assertRaises(ValueError):
                review.resolve_ref(director.read_inputs(path), records(first)["first"]["ref"])
            lone = records(generate(pairs[:1], ""))["extra"]
            self.assertEqual(lone["related"], [])
            self.assertNotIn("与主句分开", lone["reason"])
            partial = generate([["p","我支持降薪。"], ["q","开场。"], ["r","我不支持降薪。"]], "")
            self.assertEqual(partial["order"], ["q"])
            self.assertEqual(partial["status"], "needsReview")
            self.assertNotIn("数字", records(partial)["p"]["reason"])
            no_cue = generate([["x","我不建议裸辞。"], ["y","真的，不建议。"]], "")
            self.assertEqual(no_cue["order"], ["x", "y"])
            self.assertNotIn("强调", records(no_cue)["y"]["reason"])
