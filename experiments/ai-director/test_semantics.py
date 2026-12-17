import hashlib
import json
import math
import random
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import director
import polarity
import replay
import review
import semantics
import semantics_probe
import sequence
import shuffle

ENTRY = Path(__file__).with_name("semantics.py")


def case(name):
    return next(item for item in semantics_probe.CASES if item["name"] == name)


class Semantics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = director.read_inputs(director.INPUT)
        cls.report = semantics_probe.experiment()

    def test_frozen_baseline_files_unchanged(self):
        expected = (
            (director, polarity.B1_SHA256),
            (shuffle, polarity.SHUFFLE_SHA256),
            (polarity, sequence.POLARITY_SHA256),
            (sequence, semantics.SEQUENCE_SHA256),
            (review, semantics.REVIEW_SHA256),
        )
        for module, digest in expected:
            with self.subTest(module=module.__name__):
                actual = hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
                self.assertEqual(actual, digest)

    def test_public_originals_keep_original_order_and_baseline(self):
        for name, (segments, brief, _) in self.rows.items():
            with self.subTest(name=name):
                for base in semantics.BASES:
                    frozen = (polarity.decide(segments, brief) if base == "polarity"
                              else shuffle.decide(segments, brief)[base])
                    self.assertEqual(semantics.decide(segments, brief, base), frozen)

    def test_probe_groups_and_metrics(self):
        report = self.report
        self.assertEqual(len(semantics_probe.CASES), 14)
        self.assertEqual({c["category"] for c in semantics_probe.CASES},
                         {"等价重录", "强调", "疑问与断言", "引述反驳", "条件否定", "新增补录"})
        original = report["groups"]["original"]
        renamed = report["groups"]["renamed"]
        reordered = report["groups"]["reordered"]
        self.assertEqual(original["runs"], 14)
        self.assertEqual(renamed["runs"], 14 * semantics_probe.RENAME_TRIALS)
        self.assertEqual(reordered["runs"],
                         sum(math.factorial(len(c["segments"])) - 1
                             for c in semantics_probe.CASES))
        for group_name, group in report["groups"].items():
            with self.subTest(group=group_name):
                self.assertEqual(group["renameChanges"], 0)
                self.assertEqual(group["renamedBaselineChanges"], 0)
                self.assertGreater(group["replayGroups"], 0)
                sem = group["semantics"]
                base = group["baseline"]
                self.assertEqual(sem["mustKeepDropped"], 0)
                self.assertEqual(sem["extraReview"], 0)
                self.assertEqual(sem["sideTaken"], 0)
                self.assertEqual(sem["remainingFlips"], 0)
                self.assertEqual(sem["unrelatedLost"], 0)
                self.assertGreater(sem["pendingRows"], 0)
                self.assertGreater(sem["bothSelected"], base["bothSelected"])
                self.assertGreater(base["mustKeepDropped"], 0)
                self.assertGreater(base["extraReview"], 0)
                self.assertGreater(base["sideTaken"], 0)
        self.assertEqual(original["baseline"]["mustKeepDropped"], 1)
        self.assertEqual(original["baseline"]["extraReview"], 3)
        self.assertEqual(original["baseline"]["sideTaken"], 1)
        for category, groups in report["byCategory"].items():
            for group_name, methods in groups.items():
                with self.subTest(category=category, group=group_name):
                    sem = methods["semantics"]
                    self.assertEqual(sem["mustKeepDropped"], 0)
                    self.assertEqual(sem["extraReview"], 0)
                    self.assertEqual(sem["sideTaken"], 0)
                    self.assertEqual(sem["remainingFlips"], 0)
                    self.assertEqual(sem["unrelatedLost"], 0)

    def test_original_plans_and_remaining_order(self):
        cases = {item["name"]: item["original"] for item in self.report["cases"]}
        first = cases["retake-keep-both"]
        self.assertEqual(first["plan"], dict(order=["ta", "tb", "note", "tail"],
                                             drop=[], review=[]))
        self.assertEqual(first["baseline"], dict(order=["ta", "note", "tail"],
                                                 drop=["tb"], review=[]))
        self.assertEqual(first["measures"]["bothSelected"], 1)
        self.assertEqual(first["baselineMeasures"]["sideTaken"], 1)
        punctuation = cases["retake-punctuation"]
        self.assertEqual(punctuation["plan"], dict(order=["extra"], drop=[],
                                                   review=[["family", "both"]]))
        self.assertEqual(punctuation["measures"]["remainingOrder"], ["extra"])
        self.assertEqual(punctuation["replayGroups"], 1)
        ambiguous = cases["supplement-ambiguous"]
        self.assertEqual(ambiguous["plan"], dict(order=["step"], drop=[],
                                                 review=[["note"]]))
        self.assertEqual(ambiguous["measures"]["extraReview"], 0)
        self.assertEqual(ambiguous["replayGroups"], 1)
        complete = cases["retake-complete"]
        self.assertEqual(complete["plan"], dict(order=["full", "intro"],
                                                drop=["cut"], review=[]))
        self.assertEqual(complete["measures"]["mustKeepDropped"], 0)

    def test_rename_only_is_exactly_invariant(self):
        rng = random.Random(99)
        for item in semantics_probe.CASES:
            ids = [key for key, _ in item["segments"]]
            original_segments = dict(item["segments"])
            reference = semantics.decide(original_segments, item["brief"])
            for _ in range(4):
                alias = semantics_probe.alias_map(ids, rng)
                back = {alias[key]: key for key in ids}
                renamed = {alias[key]: original_segments[key] for key in ids}
                mapped = semantics_probe.remap_plan(
                    semantics.decide(renamed, item["brief"]), back)
                with self.subTest(case=item["name"]):
                    self.assertEqual(mapped, reference)

    def test_emphasis_question_and_quote_relations(self):
        emphasis = semantics.inspect_order(dict(case("emphasis-echo")["segments"]),
                                           case("emphasis-echo")["brief"])
        self.assertEqual(emphasis["plan"], dict(order=["main", "echo", "tail"],
                                                drop=[], review=[]))
        self.assertIn(dict(first="main", second="echo", rule="emphasis"), emphasis["edges"])
        self.assertEqual(emphasis["baseline"]["review"], [["echo", "main"]])

        question = dict(reversed(case("question-negated")["segments"]))
        qplan = semantics.inspect_order(question, case("question-negated")["brief"])
        self.assertEqual(qplan["plan"], dict(order=["tail", "q", "a"], drop=[], review=[]))
        self.assertIn(dict(first="q", second="a", rule="questionAnswer"), qplan["edges"])

        quote = dict(reversed(case("quote-unique")["segments"]))
        qr = semantics.inspect_order(quote, case("quote-unique")["brief"])
        self.assertEqual(qr["plan"], dict(order=["tail", "quote", "reply"],
                                          drop=[], review=[]))
        self.assertTrue(qr["released"])
        self.assertIn(dict(first="quote", second="reply", rule="rebuttal"), qr["edges"])

    def test_multiple_quote_sources_are_not_forced(self):
        data = dict(reversed(case("quote-sources")["segments"]))
        report = semantics.inspect_order(data, case("quote-sources")["brief"])
        self.assertEqual(report["plan"], dict(order=list(data), drop=[], review=[]))
        self.assertFalse(report["edges"])

    def test_conditional_negation_keeps_both_branches(self):
        for name, expected in (
            ("conditional-branches", ["tail", "yes", "no"]),
            ("conditional-otherwise", ["tail", "cond", "else"]),
        ):
            data = dict(reversed(case(name)["segments"]))
            report = semantics.inspect_order(data, case(name)["brief"])
            with self.subTest(name=name):
                self.assertEqual(report["plan"], dict(order=expected, drop=[], review=[]))
                self.assertTrue(report["edges"])
                self.assertEqual(report["baseline"]["drop"], [])

    def test_supplements_restore_or_stay_local(self):
        fake = dict(reversed(case("supplement-false-restart")["segments"]))
        report = semantics.inspect_order(fake, case("supplement-false-restart")["brief"])
        self.assertEqual(report["plan"], dict(order=["tail", "step", "note"],
                                              drop=[], review=[]))
        self.assertIn(dict(first="step", second="note", rule="supplement"), report["edges"])
        self.assertEqual(report["released"], ["note"])

        generic = dict(reversed(case("supplement-generic")["segments"]))
        generic_report = semantics.inspect_order(generic, case("supplement-generic")["brief"])
        self.assertEqual(generic_report["plan"], dict(order=["tail", "step", "note"],
                                                      drop=[], review=[]))
        self.assertIn(dict(first="step", second="note", rule="briefGroup"),
                      generic_report["edges"])

        ambiguous = dict(reversed(case("supplement-ambiguous")["segments"]))
        amb = semantics.inspect_order(ambiguous, case("supplement-ambiguous")["brief"])
        self.assertEqual(amb["plan"], dict(order=["step"], drop=[], review=[["note"]]))
        self.assertEqual(amb["released"], [])
        self.assertEqual(amb["baseline"], amb["plan"])

    def test_retake_explicit_keep_all_and_ambiguity(self):
        both = dict(reversed(case("retake-keep-both")["segments"]))
        report = semantics.inspect_order(both, case("retake-keep-both")["brief"])
        self.assertCountEqual(report["plan"]["order"], ["ta", "tb", "note", "tail"])
        self.assertLess(report["plan"]["order"].index("tb"), report["plan"]["order"].index("note"))
        self.assertLess(report["plan"]["order"].index("ta"), report["plan"]["order"].index("note"))
        self.assertEqual(report["plan"]["drop"], [])
        self.assertEqual(report["plan"]["review"], [])
        self.assertEqual(len(report["baseline"]["drop"]), 1)
        self.assertEqual(report["released"], report["baseline"]["drop"])

        pending = dict(reversed(case("retake-punctuation")["segments"]))
        p = semantics.inspect_order(pending, case("retake-punctuation")["brief"])
        self.assertEqual(p["plan"]["order"], ["extra"])
        self.assertEqual(p["plan"]["drop"], [])
        self.assertEqual([set(group) for group in p["plan"]["review"]],
                         [{"family", "both"}])

    def test_review_and_replay_handle_local_groups(self):
        rows = semantics_probe.synthetic_rows()
        for item in semantics_probe.CASES:
            segments = dict(item["segments"])
            plan = semantics.decide(segments, item["brief"])
            semantics_probe.replay_checks(rows, item, plan)
            for group in plan["review"]:
                state = semantics_probe.replay_state(item, plan, rows[item["name"]][2])
                self.assertTrue(state["groups"])
                ref = state["groups"][0]["refs"][0]
                self.assertEqual(review.resolve_ref(rows, ref), segments[ref["segmentId"]])
        item = case("supplement-ambiguous")
        segments = dict(item["segments"])
        plan = semantics.decide(segments, item["brief"])
        digest = rows[item["name"]][2]
        state = semantics_probe.replay_state(item, plan, digest)
        ref = state["groups"][0]["refs"][0]
        self.assertEqual(review.resolve_ref(rows, ref), segments["note"])
        self.assertEqual(replay.apply(state, [])["status"], "needsReview")
        answers = {answer["choice"]: answer for answer in
                   replay.alternatives(state, state["groups"][0])}
        self.assertEqual(set(answers), {"keepAll", "defer"})
        kept = replay.apply(state, [answers["keepAll"]])
        self.assertEqual(kept["after"], dict(order=["step", "note"], drop=[], review=[]))
        deferred = replay.apply(state, [answers["defer"]])
        self.assertEqual(deferred["after"], plan)
        self.assertEqual(deferred["status"], "needsReview")
        with self.assertRaises(ValueError):
            review.resolve_ref(rows, ref | {"segmentId": "other"})

        item = case("retake-punctuation")
        segments = dict(item["segments"])
        plan = semantics.decide(segments, item["brief"])
        state = semantics_probe.replay_state(item, plan, rows[item["name"]][2])
        choices = list(replay.alternatives(state, state["groups"][0]))
        selects = [answer for answer in choices if answer["choice"] == "select"]
        self.assertEqual(len(selects), 2)
        replayed = replay.apply(state, [selects[0]])
        self.assertEqual(replayed["after"]["review"], [])
        self.assertEqual(len(replayed["after"]["drop"]), 1)
        self.assertEqual(replayed["status"], "replayed")

    def test_cli_plan_audit_and_atomic_rejection(self):
        row = dict(id="memo", brief=case("supplement-ambiguous")["brief"],
                   segments=case("supplement-ambiguous")["segments"])
        second = dict(id="two", brief="保留问答。",
                      segments=[["q", "需要带证件吗？"], ["a", "需要带证件。"]])
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "in.jsonl"
            path.write_text("\n".join(json.dumps(r, ensure_ascii=False)
                                      for r in (row, second)), encoding="utf8")
            cmd = [sys.executable, "-B", str(ENTRY), "--inputs", str(path)]
            plain = subprocess.run(cmd, capture_output=True, timeout=10)
            self.assertEqual(plain.returncode, 0, plain.stderr)
            lines = [json.loads(line) for line in plain.stdout.decode("utf8").splitlines()]
            self.assertEqual([line["id"] for line in lines], ["memo", "two"])
            self.assertEqual(set(lines[0]), {"id", "order", "drop", "review"})
            self.assertEqual(lines[0]["review"], [["note"]])
            audit = subprocess.check_output(cmd + ["--audit"], timeout=10)
            records = [json.loads(line) for line in audit.decode("utf8").splitlines()]
            self.assertEqual(records[0]["plan"], {k: lines[0][k] for k in
                                                  ("order", "drop", "review")})
            self.assertEqual(records[0]["base"], "polarity")
            self.assertEqual(records[0]["baseline"], records[0]["plan"])
            parsed = director.read_inputs(path)
            refs = records[0]["reviewRefs"]
            self.assertEqual(len(refs), 1)
            self.assertEqual(review.resolve_ref(parsed, refs[0]),
                             "补充第一步，重新来。")
            for base in ("B1", "guarded", "polarity"):
                proc = subprocess.run(cmd + ["--base", base], capture_output=True, timeout=10)
                self.assertEqual(proc.returncode, 0, proc.stderr)
            for bad in ("", "{}\n", json.dumps(row) + "\n" + json.dumps(row) + "\n"):
                path.write_text(bad, encoding="utf8")
                proc = subprocess.run(cmd, capture_output=True, timeout=10)
                self.assertEqual((proc.returncode, proc.stdout), (2, b""))
            path.write_text(json.dumps(dict(id="bad", brief="", segments=[["x", "一"], ["x", "二"]]))
                            + "\n", encoding="utf8")
            proc = subprocess.run(cmd, capture_output=True, timeout=10)
            self.assertEqual((proc.returncode, proc.stdout), (2, b""))


if __name__ == "__main__":
    unittest.main()
