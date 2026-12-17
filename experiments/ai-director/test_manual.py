"""Offline tests for local manual review. Only public and self-made synthetic inputs."""
import hashlib
import json
import math
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

import director
import manual
import manual_probe
import polarity
import replay
import review
import semantics
import sequence
import shuffle

ENTRY = Path(__file__).with_name("manual.py")
REVIEW_ENTRY = Path(__file__).with_name("review.py")


def make_rows(records):
    """records: {id: (brief, [[key, text], ...])} -> rows as director.read_inputs returns."""
    rows = {}
    for name, (brief, pairs) in records.items():
        line = json.dumps(dict(id=name, brief=brief, segments=pairs),
                          ensure_ascii=False, separators=(",", ":"))
        rows[name] = (dict(pairs), brief, hashlib.sha256(line.encode()).hexdigest())
    return rows


def synthetic_records():
    return {case["name"]: (case["brief"], case["segments"])
            for case in manual_probe.CASES}


def call(*args, payload=None):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf8")
    return subprocess.run([sys.executable, str(ENTRY), *args], input=data,
                          capture_output=True, timeout=20)


def case_by_id(state, case_id):
    return next(case for case in state["cases"] if case["caseId"] == case_id)


def answer_for(state, case, choice, keep_refs=None, after_ref=None, confirmed=True):
    if keep_refs is None:
        if choice == "select":
            keep_refs = [case["refs"][0]]
        else:
            keep_refs = list(case["refs"])
    return dict(simulated=True, method=state["method"], inputDigest=state["inputDigest"],
                groupDigest=case["groupDigest"], confirmed=confirmed, choice=choice,
                keepRefs=keep_refs, afterRef=after_ref)


class Manual(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = director.read_inputs(director.INPUT)
        cls.synthetic = make_rows(synthetic_records())
        cls.report = manual_probe.experiment()

    def test_frozen_files_and_public_plans(self):
        manual.check_frozen()
        expected = (
            (director, manual.B1_SHA256),
            (shuffle, manual.SHUFFLE_SHA256),
            (polarity, manual.POLARITY_SHA256),
            (sequence, manual.SEQUENCE_SHA256),
            (review, manual.REVIEW_SHA256),
            (replay, manual.REPLAY_SHA256),
            (semantics, manual.SEMANTICS_SHA256),
        )
        for module, digest in expected:
            with self.subTest(module=module.__name__):
                actual = hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest()
                self.assertEqual(actual, digest)
        for name, (segments, brief, digest) in self.rows.items():
            with self.subTest(name=name):
                for base in manual.BASES:
                    state = manual.build_state(self.rows, name, base)
                    self.assertEqual(state["before"], semantics.decide(segments, brief, base))
                    self.assertEqual(state["method"], "semantics:" + base)
                    self.assertEqual(state["inputDigest"], digest)
                    for source in state["sources"].values():
                        self.assertEqual(review.resolve_ref(self.rows, source["ref"]),
                                         source["text"])
                    for case in state["cases"]:
                        for ref, text in zip(case["refs"], case["texts"]):
                            self.assertEqual(review.resolve_ref(self.rows, ref), text)
        listing = {item["id"]: item for item in manual.list_cases(self.rows)}
        self.assertEqual(listing["E01"]["cases"], [])
        self.assertEqual([(c["kind"], [r["segmentId"] for r in c["refs"]])
                          for c in listing["E03"]["cases"]], [("review", ["a", "b"])])
        self.assertEqual({(c["kind"], tuple(r["segmentId"] for r in c["refs"]))
                          for c in listing["E02"]["cases"]},
                         {("order", ("a", "d")), ("order", ("b", "d"))})

    def test_public_ref_lookup_and_e03_replay_reuse(self):
        state = manual.build_state(self.rows, "E03")
        case, = state["cases"]
        self.assertEqual((case["kind"], case["location"]), ("review", "review"))
        self.assertNotIn("reorder", case["allowed"])
        ref = case["refs"][0]
        proc = subprocess.run([sys.executable, str(REVIEW_ENTRY), "--lookup"],
                              input=json.dumps(ref).encode("utf8"), capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["text"], "我一共投了十份。")
        choices = list(manual.alternatives(state, case))
        self.assertEqual([item["choice"] for item in choices],
                         ["keepAll", "select", "select", "defer"])
        for item in choices:
            self.assertIsNone(item["afterRef"])
        keep_all = next(item for item in choices if item["choice"] == "keepAll")
        kept = manual.apply(state, [keep_all])
        self.assertEqual(kept["after"], dict(order=["a", "b"], drop=[], review=[]))
        self.assertEqual(kept["status"], "replayed")
        select_a = next(item for item in choices
                        if item["choice"] == "select" and
                        item["keepRefs"][0]["segmentId"] == "a")
        selected = manual.apply(state, [select_a])
        self.assertEqual(selected["after"], dict(order=["a"], drop=["b"], review=[]))
        self.assertEqual(selected["changes"], [
            dict(segmentId="a", before="review", after="keep"),
            dict(segmentId="b", before="review", after="drop")])
        defer = next(item for item in choices if item["choice"] == "defer")
        deferred = manual.apply(state, [defer])
        self.assertEqual(deferred["after"], state["before"])
        self.assertEqual(deferred["status"], "needsReview")
        self.assertEqual(deferred["pending"], [case["caseId"]])
        bad = answer_for(state, case, "reorder", keep_refs=list(reversed(case["refs"])))
        with self.assertRaisesRegex(ValueError, "invalidChoice"):
            manual.apply(state, [bad])

    def test_retake_selected_actions_and_outside_order(self):
        state = manual.build_state(self.synthetic, "retake-both-confirm")
        self.assertEqual(state["before"],
                         dict(order=["ta", "tb", "note", "tail"], drop=[], review=[]))
        case, = state["cases"]
        self.assertEqual((case["kind"], case["location"]), ("retake", "order"))
        self.assertEqual([ref["segmentId"] for ref in case["refs"]], ["ta", "tb"])
        self.assertEqual(case["texts"], ["第一步，写清你负责的模块。",
                                         "第一步，把你负责的模块写清楚。"])
        choices = list(manual.alternatives(state, case))
        self.assertEqual([item["choice"] for item in choices],
                         ["keepAll", "select", "select", "reorder", "defer"])
        empty = manual.apply(state, [])
        self.assertEqual(empty["after"], state["before"])
        self.assertEqual(empty["pending"], [case["caseId"]])
        self.assertEqual(empty["status"], "needsReview")
        keep_all = next(item for item in choices if item["choice"] == "keepAll")
        confirmed = manual.apply(state, [keep_all])
        self.assertEqual(confirmed["after"], state["before"])
        self.assertEqual((confirmed["status"], confirmed["pending"]), ("replayed", []))
        for chosen, dropped in (("ta", "tb"), ("tb", "ta")):
            item = next(a for a in choices if a["choice"] == "select"
                        and a["keepRefs"][0]["segmentId"] == chosen)
            result = manual.apply(state, [item])
            self.assertEqual(result["after"]["order"], [chosen, "note", "tail"])
            self.assertEqual(result["after"]["drop"], [dropped])
            self.assertEqual(result["changes"],
                             [dict(segmentId=dropped, before="keep", after="drop")])
            self.assertEqual([key for key in result["after"]["order"]
                              if key in ("note", "tail")], ["note", "tail"])
            self.assertEqual(result["status"], "replayed")
        reorder = next(item for item in choices if item["choice"] == "reorder")
        swapped = manual.apply(state, [reorder])
        self.assertEqual(swapped["after"],
                         dict(order=["tb", "ta", "note", "tail"], drop=[], review=[]))
        self.assertEqual(swapped["orderChanges"],
                         [dict(caseId=case["caseId"], before=["ta", "tb"], after=["tb", "ta"])])
        self.assertEqual([key for key in swapped["after"]["order"]
                          if key in ("note", "tail")], ["note", "tail"])
        self.assertEqual(swapped["status"], "replayed")
        defer = next(item for item in choices if item["choice"] == "defer")
        deferred = manual.apply(state, [defer])
        self.assertEqual(deferred["after"], state["before"])
        self.assertEqual((deferred["status"], deferred["pending"]),
                         ("needsReview", [case["caseId"]]))

    def test_retake_pending_review_actions_and_anchor(self):
        state = manual.build_state(self.synthetic, "retake-pending-review")
        self.assertEqual(state["before"],
                         dict(order=["extra"], drop=[], review=[["family", "both"]]))
        case, = state["cases"]
        self.assertEqual((case["kind"], case["location"]), ("retake", "review"))
        anchor = state["sources"]["extra"]["ref"]
        choices = list(manual.alternatives(state, case))
        self.assertEqual([item["choice"] for item in choices],
                         ["keepAll", "select", "select", "reorder", "defer"])
        for item in choices:
            if item["choice"] != "defer":
                self.assertEqual(item["afterRef"], anchor)
        keep_all = next(item for item in choices if item["choice"] == "keepAll")
        kept = manual.apply(state, [keep_all])
        self.assertEqual(kept["after"],
                         dict(order=["extra", "family", "both"], drop=[], review=[]))
        self.assertEqual(kept["changes"], [
            dict(segmentId="family", before="review", after="keep"),
            dict(segmentId="both", before="review", after="keep")])
        self.assertEqual(kept["status"], "replayed")
        select_family = next(item for item in choices
                             if item["choice"] == "select" and
                             item["keepRefs"][0]["segmentId"] == "family")
        selected = manual.apply(state, [select_family])
        self.assertEqual(selected["after"],
                         dict(order=["extra", "family"], drop=["both"], review=[]))
        self.assertEqual(selected["status"], "replayed")
        reorder = next(item for item in choices if item["choice"] == "reorder")
        swapped = manual.apply(state, [reorder])
        self.assertEqual(swapped["after"],
                         dict(order=["extra", "both", "family"], drop=[], review=[]))
        self.assertEqual(swapped["orderChanges"],
                         [dict(caseId=case["caseId"], before=["family", "both"],
                               after=["both", "family"])])
        self.assertEqual(swapped["status"], "replayed")
        defer = next(item for item in choices if item["choice"] == "defer")
        deferred = manual.apply(state, [defer])
        self.assertEqual(deferred["after"], state["before"])
        self.assertEqual(deferred["status"], "needsReview")
        for bad_anchor in (None, state["sources"]["family"]["ref"]):
            bad = answer_for(state, case, "keepAll", keep_refs=case["refs"],
                             after_ref=bad_anchor)
            with self.assertRaisesRegex(ValueError, "invalidAnchor"):
                manual.apply(state, [bad])

    def test_order_uncertain_pair_actions(self):
        state = manual.build_state(self.synthetic, "order-step-ties")
        self.assertEqual(state["before"],
                         dict(order=["m", "a", "b", "n"], drop=[], review=[]))
        case, = state["cases"]
        self.assertEqual((case["kind"], case["location"]), ("order", "order"))
        self.assertEqual([ref["segmentId"] for ref in case["refs"]], ["a", "b"])
        self.assertIn("unknown", case["reason"])
        choices = list(manual.alternatives(state, case))
        self.assertEqual([item["choice"] for item in choices], ["keepAll", "reorder", "defer"])
        keep_all = next(item for item in choices if item["choice"] == "keepAll")
        self.assertEqual(manual.apply(state, [keep_all])["after"], state["before"])
        reorder = next(item for item in choices if item["choice"] == "reorder")
        swapped = manual.apply(state, [reorder])
        self.assertEqual(swapped["after"],
                         dict(order=["m", "b", "a", "n"], drop=[], review=[]))
        self.assertEqual(swapped["orderChanges"],
                         [dict(caseId=case["caseId"], before=["a", "b"], after=["b", "a"])])
        self.assertEqual([key for key in swapped["after"]["order"]
                          if key in ("m", "n")], ["m", "n"])
        self.assertEqual(swapped["status"], "replayed")
        bad_select = answer_for(state, case, "select", keep_refs=[case["refs"][0]])
        with self.assertRaisesRegex(ValueError, "invalidChoice"):
            manual.apply(state, [bad_select])
        bad_unchanged = answer_for(state, case, "reorder", keep_refs=case["refs"])
        with self.assertRaisesRegex(ValueError, "unchangedOrder"):
            manual.apply(state, [bad_unchanged])
        bad_dup = answer_for(state, case, "reorder",
                             keep_refs=[case["refs"][0], case["refs"][0]])
        with self.assertRaisesRegex(ValueError, "invalidReorder"):
            manual.apply(state, [bad_dup])
        defer = next(item for item in choices if item["choice"] == "defer")
        deferred = manual.apply(state, [defer])
        self.assertEqual(deferred["after"], state["before"])
        self.assertEqual(deferred["status"], "needsReview")

        cycle_state = manual.build_state(self.synthetic, "order-cycle")
        cycle_case, = cycle_state["cases"]
        self.assertIn("cycle", cycle_case["reason"])
        cycle_reorder = next(item for item in manual.alternatives(cycle_state, cycle_case)
                             if item["choice"] == "reorder")
        self.assertEqual(manual.apply(cycle_state, [cycle_reorder])["after"]["order"],
                         ["r", "q"])

    def test_overlapping_and_conflicting_order_cases_rejected(self):
        state = manual.build_state(self.synthetic, "order-multiple-sources")
        self.assertEqual(len(state["cases"]), 3)
        first, second = state["cases"][:2]
        first_answer = answer_for(state, first, "reorder",
                                  keep_refs=list(reversed(first["refs"])))
        second_answer = answer_for(state, second, "reorder",
                                   keep_refs=list(reversed(second["refs"])))
        result = manual.apply(state, [first_answer])
        self.assertEqual(result["status"], "needsReview")
        self.assertNotIn(first["caseId"], result["pending"])
        self.assertEqual(len(result["pending"]), 2)
        with self.assertRaisesRegex(ValueError, "overlappingLocalCases"):
            manual.apply(state, [first_answer, second_answer])
        public = manual.build_state(self.rows, "E02")
        reorder_ad = answer_for(public, public["cases"][0], "reorder",
                                keep_refs=list(reversed(public["cases"][0]["refs"])))
        keep_bd = answer_for(public, public["cases"][1], "keepAll",
                             keep_refs=public["cases"][1]["refs"])
        with self.assertRaisesRegex(ValueError, "conflictingLocalOrder"):
            manual.apply(public, [reorder_ad, keep_bd])

    def test_generic_review_and_single_supplement(self):
        state = manual.build_state(self.synthetic, "generic-review")
        case, = state["cases"]
        self.assertEqual((case["kind"], case["location"]), ("review", "review"))
        self.assertEqual(case["allowed"], ["keepAll", "select", "defer"])
        choices = list(manual.alternatives(state, case))
        self.assertEqual([item["choice"] for item in choices],
                         ["keepAll", "select", "select", "defer"])
        for item in choices:
            if item["choice"] != "defer":
                self.assertIsNone(item["afterRef"])

        supplement = manual.build_state(self.synthetic, "supplement-review")
        single, = supplement["cases"]
        self.assertEqual((single["kind"], single["location"]), ("review", "review"))
        self.assertEqual(single["allowed"], ["keepAll", "defer"])
        self.assertEqual([item["choice"] for item in manual.alternatives(supplement, single)],
                         ["keepAll", "defer"])
        choices = list(manual.alternatives(supplement, single))
        keep_all = next(item for item in choices if item["choice"] == "keepAll")
        self.assertEqual(keep_all["afterRef"], supplement["sources"]["step"]["ref"])
        kept = manual.apply(supplement, [keep_all])
        self.assertEqual(kept["after"], dict(order=["step", "note"], drop=[], review=[]))
        self.assertEqual(kept["changes"],
                         [dict(segmentId="note", before="review", after="keep")])
        bad_select = answer_for(supplement, single, "select",
                                keep_refs=[single["refs"][0]])
        with self.assertRaisesRegex(ValueError, "invalidChoice"):
            manual.apply(supplement, [bad_select])
        bad_anchor = answer_for(supplement, single, "keepAll",
                                keep_refs=single["refs"], after_ref=None)
        with self.assertRaisesRegex(ValueError, "invalidAnchor"):
            manual.apply(supplement, [bad_anchor])
        control = manual.build_state(self.synthetic, "retake-complete-control")
        self.assertEqual(control["cases"], [])
        empty = manual.apply(control, [])
        self.assertEqual((empty["after"], empty["status"], empty["pending"]),
                         (control["before"], "replayed", []))

    def test_editing_an_alternative_cannot_change_validation_references(self):
        for field in ("keepRefs", "afterRef"):
            with self.subTest(field=field):
                state = manual.build_state(self.synthetic, "retake-pending-review")
                original = deepcopy(state)
                choices = list(manual.alternatives(state, state["cases"][0]))
                other_choices = deepcopy(choices[1:])
                answer = choices[0]
                ref = answer["keepRefs"][0] if field == "keepRefs" else answer["afterRef"]
                ref["segmentDigest"] = "stale"
                with self.assertRaises(ValueError):
                    manual.apply(state, [answer])
                self.assertEqual(state, original)
                self.assertEqual(choices[1:], other_choices)

    def test_stale_or_mutated_answers_rejected(self):
        state = manual.build_state(self.synthetic, "retake-both-confirm")
        case, = state["cases"]
        valid = next(item for item in manual.alternatives(state, case)
                     if item["choice"] == "select")
        bads = [
            valid | {"groupDigest": "stale"},
            valid | {"inputDigest": "stale"},
            valid | {"method": state["method"] + ":other"},
            valid | {"confirmed": 1},
            valid | {"confirmed": False},
            valid | {"simulated": False},
            valid | {"extra": True},
            {key: value for key, value in valid.items() if key != "confirmed"},
            valid | {"keepRefs": [dict(valid["keepRefs"][0], segmentDigest="0" * 64)]},
            valid | {"keepRefs": [state["sources"]["note"]["ref"]]},
            valid | {"afterRef": state["sources"]["note"]["ref"]},
            valid | {"choice": "other"},
            valid | {"choice": "keepAll"},
        ]
        for n, bad in enumerate(bads):
            with self.subTest(n=n):
                with self.assertRaises(ValueError):
                    manual.apply(state, [bad])
        with self.assertRaisesRegex(ValueError, "unknownOrRepeatedGroup"):
            manual.apply(state, [valid, valid])
        with self.assertRaises(ValueError):
            manual.apply(state, "not-a-list")
        other_base = manual.build_state(self.synthetic, "retake-both-confirm", "B1")
        self.assertNotEqual(other_base["method"], state["method"])
        with self.assertRaises(ValueError):
            manual.apply(other_base, [valid])
        records = synthetic_records()
        brief, segments = records["retake-both-confirm"]
        # Change the brief only, then the first utterance text only, then segment order.
        variants = [
            make_rows({"retake-both-confirm": (brief + "。", segments)}),
            make_rows({"retake-both-confirm": (brief, [[segments[0][0], segments[0][1] + "。"]] +
                                               segments[1:])}),
            make_rows({"retake-both-confirm": (brief, list(reversed(segments)))}),
        ]
        for variant_rows in variants:
            with self.subTest(brief_or_text=list(variant_rows)):
                variant_state = manual.build_state(variant_rows, "retake-both-confirm")
                with self.assertRaises(ValueError):
                    manual.apply(variant_state, [valid])

    def test_cli_modes_atomic_rejection_and_expiry(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            records = {name: synthetic_records()[name]
                       for name in ("retake-both-confirm", "retake-pending-review",
                                    "order-cycle", "retake-complete-control")}
            path = folder / "inputs.jsonl"
            lines = [json.dumps(dict(id=name, brief=records[name][0],
                                     segments=records[name][1]), ensure_ascii=False)
                     for name in records]
            path.write_text("\n".join(lines), encoding="utf8")
            parsed = director.read_inputs(path)
            plain = call("--inputs", path)
            self.assertEqual(plain.returncode, 0, plain.stderr)
            plans = [json.loads(line) for line in plain.stdout.decode("utf8").splitlines()]
            self.assertEqual([item["id"] for item in plans], list(records))
            for item in plans:
                segments, brief, _ = parsed[item["id"]]
                self.assertEqual({k: item[k] for k in ("order", "drop", "review")},
                                 semantics.decide(segments, brief, "polarity"))
            listing = call("--inputs", path, "--cases")
            self.assertEqual(listing.returncode, 0, listing.stderr)
            listed = {json.loads(line)["id"]: json.loads(line)
                      for line in listing.stdout.decode("utf8").splitlines()}
            self.assertEqual(len(listed), 4)
            self.assertTrue(listed["retake-both-confirm"]["cases"][0]["refs"])
            self.assertEqual(listed["retake-complete-control"]["cases"], [])
            for row in listed.values():
                for case in row["cases"]:
                    for ref, text in zip(case["refs"], case["texts"]):
                        self.assertEqual(review.resolve_ref(parsed, ref), text)
            demo = call("--inputs", path, "--case", "retake-both-confirm", "--demo")
            self.assertEqual(demo.returncode, 0, demo.stderr)
            payload = json.loads(demo.stdout)
            self.assertIs(payload["simulated"], True)
            self.assertEqual(len(payload["cases"]), 1)
            select = next(item["answer"] for item in payload["examples"]
                          if item["answer"]["choice"] == "select")
            applied = call("--inputs", path, "--case", "retake-both-confirm",
                           "--stdin", payload=[select])
            self.assertEqual(applied.returncode, 0, applied.stderr)
            saved = json.loads(applied.stdout)
            expected = next(item for item in payload["examples"]
                            if item["answer"] == select)
            self.assertEqual(saved["after"], expected["after"])
            self.assertEqual(saved["changes"], expected["changes"])
            director.validate(saved["after"], parsed["retake-both-confirm"][0])
            pending = call("--inputs", path, "--case", "retake-both-confirm", "--stdin", payload=[])
            self.assertEqual(pending.returncode, 3, pending.stderr)
            self.assertEqual(json.loads(pending.stdout)["status"], "needsReview")
            clean = call("--inputs", path, "--case", "retake-complete-control",
                         "--stdin", payload=[])
            self.assertEqual(clean.returncode, 0, clean.stderr)
            self.assertEqual(json.loads(clean.stdout)["status"], "replayed")
            stale = select | {"groupDigest": "stale"}
            rejected = call("--inputs", path, "--case", "retake-both-confirm",
                            "--stdin", payload=[select, stale])
            self.assertEqual((rejected.returncode, rejected.stdout), (2, b""))
            self.assertTrue(rejected.stderr)
            for args, data in (
                (("--inputs", path, "--case", "retake-both-confirm", "--stdin"), b"{}"),
                (("--inputs", path, "--case", "retake-both-confirm", "--stdin"), b"not json"),
                (("--inputs", path, "--case", "missing", "--stdin"), b"[]"),
                (("--inputs", path, "--case", "retake-both-confirm"), b""),
                (("--inputs", path, "--demo", "--stdin"), b"[]"),
                (("--inputs", path, "--cases", "--case", "retake-both-confirm"), b""),
            ):
                proc = call(*args, payload=data)
                self.assertEqual((proc.returncode, proc.stdout), (2, b""), args)
            empty = folder / "empty.jsonl"
            empty.write_text("", encoding="utf8")
            proc = call("--inputs", empty)
            self.assertEqual((proc.returncode, proc.stdout), (2, b""))
            duplicate = folder / "duplicate.jsonl"
            duplicate.write_text(lines[0] + "\n" + lines[0] + "\n", encoding="utf8")
            proc = call("--inputs", duplicate)
            self.assertEqual((proc.returncode, proc.stdout), (2, b""))
            # An answer becomes stale when the input file is edited.
            changed = folder / "changed.jsonl"
            modified = [json.loads(line) for line in lines]
            modified[0]["brief"] = modified[0]["brief"] + "。"
            changed.write_text("\n".join(json.dumps(item, ensure_ascii=False)
                                         for item in modified), encoding="utf8")
            proc = call("--inputs", changed, "--case", "retake-both-confirm",
                        "--stdin", payload=[select])
            self.assertEqual((proc.returncode, proc.stdout), (2, b""))

    def test_probe_metrics_and_variant_invariance(self):
        totals = self.report["totals"]
        self.assertEqual(totals["renamedStates"],
                         len(manual_probe.CASES) * manual_probe.RENAME_TRIALS)
        self.assertEqual(totals["renameChanges"], 0)
        self.assertEqual(totals["orderVariants"],
                         sum(math.factorial(len(case["segments"])) - 1
                             for case in manual_probe.CASES))
        self.assertEqual(totals["outsideViolations"], 0)
        self.assertGreater(totals["retakeCases"], 0)
        self.assertGreater(totals["reviewCases"], 0)
        self.assertGreater(totals["orderCases"], 0)
        for choice in ("keepAll", "select", "reorder", "defer"):
            self.assertGreater(totals["choice:" + choice], 0)
        self.assertEqual(totals["alternativesChecked"], totals["actionsChecked"])
        self.assertEqual(totals["staleChecked"], totals["staleRejected"])
        self.assertGreater(totals["staleRejected"], 0)
        self.assertEqual(totals["overlapChecked"], totals["overlapRejected"])
        self.assertGreater(totals["overlapRejected"], 0)
        self.assertEqual(totals["batchResolved"], totals["deferBatchChecked"])
        self.assertGreater(totals["batchResolved"], 0)
        self.assertGreater(totals["refLookups"], 0)
        records = {item["name"]: item for item in self.report["cases"]}
        self.assertEqual(records["retake-both-confirm"]["before"],
                         dict(order=["ta", "tb", "note", "tail"], drop=[], review=[]))
        self.assertEqual(len(records["order-multiple-sources"]["cases"]), 3)
        self.assertTrue(any(c["kind"] == "retake" and c["location"] == "order"
                            for c in records["retake-both-confirm"]["cases"]))
        self.assertTrue(any(c["kind"] == "retake" and c["location"] == "review"
                            for c in records["retake-pending-review"]["cases"]))


if __name__ == "__main__":
    unittest.main()
