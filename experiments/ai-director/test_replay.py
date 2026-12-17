"""Editor responses are synthetic, never a record of actual consent."""
import json
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import director
import replay
import review
import shuffle

ENTRY = Path(__file__).with_name("replay.py")


def call(case, *args, payload=None):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return subprocess.run([sys.executable, ENTRY, case, *args], input=data,
                          capture_output=True, timeout=5)


class Replay(unittest.TestCase):
    def demo(self, case):
        proc = call(case, "--demo")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertIs(data["simulated"], True)
        return data

    def test_no_answer_never_picks_a_side(self):
        for args in ((), ("--stdin",)):
            result = call("E03", *args, payload=[])
            self.assertEqual(result.returncode, 3, result.stderr)
            record = json.loads(result.stdout)
            self.assertEqual(record["before"], dict(order=[], drop=[], review=[["a", "b"]]))
            self.assertEqual(record["after"], record["before"])
            self.assertEqual(record["changes"], [])
            self.assertEqual(record["status"], "needsReview")

    def test_e03_independent_forks_from_actual_quotes(self):
        demo = self.demo("E03")
        self.assertEqual([s["text"] for s in demo["sources"].values()],
                         ["我一共投了十份。", "我一共投了十五份。"])
        self.assertEqual([r["after"]["order"] for r in demo["examples"]],
                         [["a"], ["b"], ["a", "b"], []])
        for entry in demo["examples"]:
            answer = entry["answer"]
            self.assertIs(answer["simulated"], True)
            result = call("E03", "--stdin", payload=[answer])
            self.assertEqual(result.returncode, 0 if answer["confirmed"] else 3, result.stderr)
            saved = json.loads(result.stdout)
            self.assertEqual(saved["after"], entry["after"])
            self.assertEqual(saved["changes"], entry["changes"])
            director.validate(saved["after"], demo["sources"])
            if answer["choice"] == "defer":
                self.assertEqual(saved["after"], demo["before"])
                self.assertEqual(saved["changes"], [])
            else:
                self.assertFalse(saved["after"]["review"])
                self.assertEqual(len(saved["changes"]), 2)

    def test_supplement_restores_at_explicit_anchor_only(self):
        demo = self.demo("supplement")
        self.assertEqual(demo["before"], dict(order=["step"], drop=[], review=[["note"]]))
        restore, defer = demo["examples"]
        self.assertEqual(restore["answer"]["afterRef"], demo["sources"]["step"]["ref"])
        self.assertEqual(restore["after"], dict(order=["step", "note"], drop=[], review=[]))
        self.assertEqual(restore["changes"], [dict(segmentId="note", before="review", after="keep")])
        self.assertEqual(defer["after"], demo["before"])
        for anchor in (None, demo["sources"]["note"]["ref"]):
            self.assert_rejected("supplement", [restore["answer"] | {"afterRef": anchor}])

    def test_method_binding_even_with_identical_original_groups(self):
        for case in ("E03", "supplement"):
            guarded = self.demo(case)
            answer = guarded["examples"][0]["answer"]
            baseline = json.loads(call(case, "--method", "B1", "--demo").stdout)
            if case == "E03":
                self.assertEqual(baseline["before"], guarded["before"])
                self.assertNotEqual(baseline["groups"][0]["groupDigest"], answer["groupDigest"])
            else:
                self.assertEqual(baseline["before"], dict(order=["step"], drop=["note"], review=[]))
                self.assertEqual(baseline["examples"], [])
            for item in (answer, answer | {"method": "B1"}):
                proc = call(case, "--method", "B1", "--stdin", payload=[item])
                self.assertEqual((proc.returncode, proc.stdout), (2, b""), proc.stderr)

    def test_all_sources_resolve_and_baselines_stay_frozen(self):
        rows = director.read_inputs(director.INPUT) | director.read_inputs(shuffle.EXTRA)
        for case, (segments, brief, _) in rows.items():
            frozen = shuffle.decide(segments, brief)
            for method in shuffle.METHODS:
                with self.subTest(case=case, method=method):
                    data = replay.run(rows, case, method=method, demo=True)
                    self.assertEqual(data["before"], frozen[method])
                    self.assertEqual(list(data["sources"]), list(segments))
                    for key, source in data["sources"].items():
                        self.assertEqual(review.resolve_ref(rows, source["ref"]), segments[key])
                    for entry in data["examples"]:
                        plan = entry["after"]
                        director.validate(plan, segments)
                        for field in ("order", "drop"):
                            old = frozen[method][field]
                            self.assertEqual([k for k in plan[field] if k in old], old)

    def assert_rejected(self, case, answers):
        proc = call(case, "--stdin", payload=answers)
        self.assertEqual((proc.returncode, proc.stdout), (2, b""), proc.stderr)

    def test_reject_stale_swapped_or_unconfirmed(self):
        demo = self.demo("E03")
        select, other, both, defer = [r["answer"] for r in demo["examples"]]
        ref = select["keepRefs"][0]
        invalid = [
            [select, select], [select, other], [select, both], [select, defer],
            [select | {"confirmed": False}], [select | {"confirmed": 1}],
            [select | {"simulated": False}], [select | {"inputDigest": "old"}],
            [select | {"groupDigest": "wrong"}], [select | {"keepRefs": [ref | {"segmentId": "b"}]}],
            [select | {"keepRefs": [ref | {"inputDigest": "old"}]}],
            [select | {"keepRefs": [ref | {"segmentDigest": "bad"}]}],
            [both | {"keepRefs": [ref, ref]}], [both | {"keepRefs": [ref]}],
            [defer | {"keepRefs": [ref]}], [select | {"order": ["b"]}],
            json.dumps([select]).replace('"confirmed": true', '"confirmed": false, "confirmed": true').encode(),
            b'null', {}, [None], [select | {"afterRef": ref}], [select | {"choice": "other"}],
            [defer | {"confirmed": True}], [select | {"simulated": 1}],
            [{k: v for k, v in select.items() if k != "confirmed"}],
        ]
        for n, answers in enumerate(invalid):
            with self.subTest(n=n):
                self.assert_rejected("E03", answers)
        self.assert_rejected("supplement", [select])
        self.assert_rejected("E03", [select | {"keepRefs": [self.demo("supplement")["sources"]["note"]["ref"]]}])

    def test_group_scope_and_changed_input(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "inputs.jsonl"
            parts = [["h", "第三步，检查附件。"], ["a", "第二步，投了十份。"], ["q", "试音，重新开始。"],
                     ["p", "第一步，选岗位。"], ["b", "第二步，投了十五份。"],
                     ["x", "第四步，共十人。"], ["y", "第四步，共五人。"]]

            def rows(brief):
                path.write_text(json.dumps(dict(id="test", brief=brief, segments=parts)), encoding="utf8")
                return director.read_inputs(path)

            original = rows("按顺序。")
            demo = replay.run(original, "test", demo=True)
            self.assertEqual(demo["before"], dict(order=["p", "h"], drop=["q"], review=[["a", "b"], ["x", "y"]]))
            answer = demo["examples"][1]["answer"] | {"afterRef": demo["sources"]["p"]["ref"]}
            saved = deepcopy(answer)
            result = replay.run(original, "test", [answer])
            self.assertEqual(result["after"], dict(order=["p", "b", "h"], drop=["q", "a"], review=[["x", "y"]]))
            self.assertEqual(result["status"], "needsReview")
            self.assertEqual({r["segmentId"] for r in result["changes"]}, {"a", "b"})
            self.assertEqual(result, replay.run(original, "test", [answer]))
            self.assertEqual(answer, saved)
            self.assertEqual(demo["before"], result["before"])
            second = demo["examples"][4]["answer"]
            expected = dict(order=["p", "b", "h", "x"], drop=["q", "a", "y"], review=[])
            for batch in ([answer, second], [second, answer]):
                self.assertEqual(replay.run(original, "test", batch)["after"], expected)
            with self.assertRaisesRegex(ValueError, "ambiguousInsertionOrder"):
                replay.run(original, "test", [answer, second | {"afterRef": answer["afterRef"]}])
            with self.assertRaises(ValueError):
                replay.run(original, "test", [answer, second | {"keepRefs": answer["keepRefs"]}])
            for wrong in ("p", "q", "x"):
                with self.assertRaises(ValueError):
                    replay.run(original, "test", [answer | {"keepRefs": [demo["sources"][wrong]["ref"]]}])
            with self.assertRaises(ValueError):
                replay.run(rows("按顺序。内容已更新。"), "test", [answer])
            parts[0][1] = "第三步，核对附件。"
            with self.assertRaises(ValueError):
                replay.run(rows("按顺序。"), "test", [answer])
            parts[0][1] = "第三步，检查附件。"
            parts.reverse()
            with self.assertRaises(ValueError):
                replay.run(rows("按顺序。"), "test", [answer])

    def test_keep_all_cannot_abandon_third_alternative(self):
        demo = self.demo("negative-chain")
        both = next(r["answer"] for r in demo["examples"] if r["answer"]["choice"] == "keepAll")
        self.assertEqual(len(both["keepRefs"]), 3)
        self.assert_rejected("negative-chain", [both | {"keepRefs": both["keepRefs"][1:]}])
        self.assert_rejected("negative-chain", [both | {"keepRefs": both["keepRefs"][::-1]}])
