"""Black-box acceptance of local review. Run from the repository root."""
import hashlib
import itertools
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import score
from semantics_eval import MODULES, git

REV = "bceb9665425941d3d0b5da7cadae14776587c9bf"
EDITOR = "4ddcd727dd45d9d073f3b753ce3bd0f8a2d77889"
FRONTEND = "3017c2681c080b07a440f4ce1adcdf967a12f0cd"
FIXTURE = score.ROOT / "manual/inputs.jsonl"

# Post-confirmation editorial targets, independent of the candidate's examples.
# Each action gives the local case, choice, ordered members and insertion anchor.
TARGETS = {
    "M01": (["v", "u"], []),
    "M02": (["h", "q", "t"], [("review:p+q", "select", ["q"], "h"),
                               ("order:h+t", "keepAll", ["h", "t"], None)]),
    "M03": (["s", "n"], [("retake:f+s", "select", ["s"], None)]),
    "M04": (["box", "tag"], [("order:tag+box", "reorder", ["box", "tag"], None)]),
    "M05": (["g", "y", "x"], [("retake:x+y", "reorder", ["y", "x"], "g")]),
    "M06": (["a", "b", "c"], [("order:c+a", "reorder", ["a", "c"], None)]),
    "M07": (["h", "i", "t", "l"], [("review:i+j", "select", ["i"], "h"),
                                   ("review:k+l", "select", ["l"], "t"),
                                   ("order:h+t", "keepAll", ["h", "t"], None)]),
    "M08": (["y"], []),  # Only an order pair is offered. Test select separately.
    "M09": (["p", "q"], [("order:p+q", "keepAll", ["p", "q"], None)]),
}


def invoke(root, module, *args, payload=None, code=0, reason=None):
    cmd = [sys.executable, "-B", "-E", "-S", "-X", "utf8",
           f"experiments/ai-director/{module}.py", *args]
    run = subprocess.run(cmd, cwd=root, input=json.dumps(payload).encode(),
                         capture_output=True, timeout=30)
    if run.returncode != code or (reason and (run.stdout or not run.stderr.rstrip().endswith(reason.encode()))):
        raise AssertionError((module, args, run.returncode, run.stderr.decode(), run.stdout[:100]))
    return run.stdout


def answer(state, case_id, choice, keep=(), anchor=None):
    case = next(c for c in state["cases"] if c["caseId"] == case_id)
    refs = state["sources"]
    return dict(simulated=True, method=state["method"], inputDigest=state["inputDigest"],
                groupDigest=case["groupDigest"], confirmed=choice != "defer", choice=choice,
                keepRefs=[refs[k]["ref"] for k in keep], afterRef=refs[anchor]["ref"] if anchor else None)


def passed(key, row, plan):
    order, _ = TARGETS[key]
    label = dict(id=key, keep=order, drop=sorted(dict(row["segments"]).keys() - set(order)),
                 before=[list(pair) for pair in zip(order, order[1:])])
    report = score.report({key: row}, {key: label}, {}, {key: dict(id=key, **plan)})
    return report["cases"][0]["status"] == "pass"


class ManualAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        runtime = cls.root / "experiments/ai-director"
        runtime.mkdir(parents=True)
        for name in (*MODULES, "manual", "editor_probe"):
            rev = EDITOR if name == "editor_probe" else REV
            (runtime / f"{name}.py").write_bytes(git("show", f"{rev}:experiments/ai-director/{name}.py"))
        (cls.root / "eval").mkdir()
        cls.path = cls.root / "eval/inputs.jsonl"
        cls.path.write_bytes(FIXTURE.read_bytes())
        cls.inputs = score.read(FIXTURE)
        cls.states = {}
        for key in TARGETS:
            cls.states[key] = cls.replay(key, [], 0 if key == "M01" else 3)

    @classmethod
    def replay(cls, key, answers, code=0, reason=None, base="polarity"):
        raw = invoke(cls.root, "manual", "--inputs", "eval/inputs.jsonl", "--base", base,
                     "--case", key, "--stdin", payload=answers, code=code, reason=reason)
        return json.loads(raw) if raw else None

    def test_unanswered_and_deferred(self):
        raw = invoke(self.root, "semantics", "--inputs", "eval/inputs.jsonl")
        frozen = {r.pop("id"): r for r in map(json.loads, raw.splitlines())}
        self.assertEqual(self.inputs.keys(), TARGETS.keys())
        for key, state in self.states.items():
            ids = [c["caseId"] for c in state["cases"]]
            self.assertEqual(state["before"], frozen[key])
            attempts = [state]
            if ids:
                attempts.append(self.replay(key, [answer(state, i, "defer") for i in ids], 3))
            for result in attempts:
                self.assertEqual(result["after"], frozen[key])
                self.assertEqual(result["pending"], ids)
                self.assertEqual(result["status"], "needsReview" if ids else "replayed")
                self.assertEqual(result["changes"] + result["orderChanges"] + result["moot"], [])
        print("local cases", sum(len(s["cases"]) for s in self.states.values()))

    def test_editorial_outcomes(self):
        outcomes = {}
        for key, state in self.states.items():
            initial = passed(key, self.inputs[key], state["before"])
            actions = TARGETS[key][1]
            result = self.replay(key, [answer(state, *a) for a in actions],
                                 3 if key in ("M06", "M08") else 0)
            final = passed(key, self.inputs[key], result["after"])
            if not final or result["pending"]:
                outcome = "open"
            elif not state["cases"] and initial:
                outcome = "automatic"
            elif initial:
                outcome = "confirmation"
            else:
                outcome = "recovered"
            outcomes.setdefault(outcome, []).append(key)
            if key == "M06":
                self.assertTrue(final)
                self.assertEqual(result["pending"], ["order:c+b", "order:b+a"])
            elif key == "M08":
                self.assertFalse(final)
            else:
                self.assertEqual(result["status"], "replayed")
                self.assertEqual(result["after"]["order"], TARGETS[key][0])
        print("outcomes", outcomes)
        self.assertEqual(outcomes, dict(automatic=["M01"], confirmation=["M09"],
                                       recovered=["M02", "M03", "M04", "M05", "M07"],
                                       open=["M06", "M08"]))

    def test_local_changes(self):
        for key in ("M02", "M03", "M04", "M05", "M06", "M07"):
            state = self.states[key]
            for action in TARGETS[key][1]:
                if action[1] == "keepAll":
                    continue
                case = next(c for c in state["cases"] if c["caseId"] == action[0])
                members = {r["segmentId"] for r in case["refs"]}
                result = self.replay(key, [answer(state, *action)], 3 if len(state["cases"]) > 1 else 0)
                before, after = state["before"], result["after"]
                for field in ("order", "drop"):
                    self.assertEqual([k for k in before[field] if k not in members],
                                     [k for k in after[field] if k not in members])
                self.assertEqual([g for g in before["review"] if members.isdisjoint(g)], after["review"])
                self.assertEqual(result["pending"], [c["caseId"] for c in state["cases"] if c != case])
                if action[1] == "reorder":
                    self.assertEqual(result["orderChanges"], [dict(caseId=action[0],
                        before=[r["segmentId"] for r in case["refs"]], after=action[2])])

    def test_all_fully_confirmed_order_choices(self):
        # No select/drop here, so a deferred or unanswered pair can never become moot.
        for key in ("M06", "M08"):
            state = self.states[key]
            options = []
            for case in state["cases"]:
                self.assertCountEqual(case["allowed"], ["keepAll", "reorder", "defer"])
                ids = [r["segmentId"] for r in case["refs"]]
                options.append([answer(state, case["caseId"], "keepAll", ids),
                                answer(state, case["caseId"], "reorder", ids[::-1])])
            accepted = 0
            for batch in itertools.product(*options):
                swaps = [a for a in batch if a["choice"] == "reorder"]
                if len(swaps) > 1:
                    self.replay(key, batch, 2, "overlappingLocalCases")
                elif key == "M06" and swaps and swaps[0]["groupDigest"] == options[1][1]["groupDigest"]:
                    self.replay(key, batch, 2, "conflictingLocalOrder")
                else:
                    result = self.replay(key, batch)
                    self.assertEqual(result["pending"], [])
                    self.assertFalse(passed(key, self.inputs[key], result["after"]))
                    accepted += 1
            self.assertEqual(accepted, 3 if key == "M06" else 2)
            print(key, "accepted without meeting target", accepted, "of", 2**len(options))

    def test_rejections(self):
        state = self.states["M07"]
        first, second, _ = [answer(state, *a) for a in TARGETS["M07"][1]]
        self.replay("M07", [first, dict(second, keepRefs=first["keepRefs"])], 2, "invalidSelection")
        self.replay("M07", [first, first], 2, "unknownOrRepeatedGroup")
        self.replay("M07", [first, dict(second, afterRef=first["afterRef"])], 2, "ambiguousInsertionOrder")
        self.replay("M07", [dict(first, afterRef=None)], 2, "invalidAnchor")
        self.replay("M07", [dict(first, confirmed=False)], 2, "missingConfirmation")
        self.replay("M07", [dict(first, inputDigest="0"*64)], 2, "staleAnswer")
        self.replay("M07", [first], 2, "unknownOrRepeatedGroup", base="B1")
        self.replay("M08", [answer(self.states["M08"], "order:x+y", "select", ["y"])], 2, "invalidChoice")
        s = self.states["M06"]
        self.replay("M06", [answer(s, c["caseId"], "reorder",
                    [r["segmentId"] for r in reversed(c["refs"])]) for c in s["cases"]],
                    2, "overlappingLocalCases")
        try:
            for field in ("brief", "text", "order"):
                row = json.loads(json.dumps(self.inputs["M07"]))
                if field == "brief":
                    row["brief"] += "请再确认。"
                elif field == "text":
                    row["segments"][0][1] += "请签到。"
                else:
                    row["segments"].reverse()
                self.path.write_text(json.dumps(row, ensure_ascii=False, separators=(",", ":")), encoding="utf8")
                self.replay("M07", [first], 2, "unknownOrRepeatedGroup")
        finally:
            self.path.write_bytes(FIXTURE.read_bytes())

    def test_source_lookup(self):
        count = 0
        for line in FIXTURE.read_bytes().splitlines():
            row = json.loads(line)
            state = self.states[row["id"]]
            for key, text in row["segments"]:
                pair = json.dumps([key, text], ensure_ascii=False, separators=(",", ":")).encode()
                ref = dict(inputId=row["id"], inputDigest=hashlib.sha256(line).hexdigest(),
                           segmentId=key, segmentDigest=hashlib.sha256(pair).hexdigest())
                self.assertEqual(state["sources"][key], dict(text=text, ref=ref))
                raw = invoke(self.root, "review", "--lookup", payload=ref)
                self.assertEqual(json.loads(raw), dict(text=text, ref=ref))
                count += 1
            for case in state["cases"]:
                self.assertEqual(case["texts"], [dict(row["segments"])[r["segmentId"]] for r in case["refs"]])
                for r in case["refs"]:
                    self.assertEqual(r, state["sources"][r["segmentId"]]["ref"])
        invoke(self.root, "review", "--lookup", payload=dict(ref, segmentDigest="0"*64),
               code=2, reason="staleSource")
        print("source lookups", count)

    def test_editor_examples(self):
        try:
            self.path.write_bytes((score.ROOT / "inputs.jsonl").read_bytes())
            report = json.loads(invoke(self.root, "editor_probe"))
            self.assertEqual([report[k] for k in ("simulated", "reviewOnly", "written")], [True, True, False])
            self.assertEqual(report["rejections"], ["staleRevision", "staleTranscript"])
            selected, deferred, swapped = report["examples"]
            self.assertEqual(selected["after"], dict(order=["a"], drop=["b"], review=[]))
            self.assertIsNone(selected["clipOrder"])
            self.assertEqual(deferred["pending"], ["review:a+b"])
            self.assertEqual(swapped["clipOrder"], ["clip-91", "clip-25", "clip-17"])
            self.assertEqual(swapped["pending"], ["order:b+d"])
            # Same text and answer, different external head. Count actual calls to manual.apply.
            observed = subprocess.check_output([sys.executable, "-B", "-I", "-S", "-c", """
import json, sys
from copy import deepcopy
from unittest.mock import patch
sys.path.insert(0, 'experiments/ai-director')
import director, manual, editor_probe
rows = director.read_inputs(director.INPUT)
proposal = json.load(sys.stdin)
results = []
for change in ('revision', 'transcriptRef'):
    current = deepcopy(editor_probe.HEADS['E02'])
    if change == 'revision':
        current['revision'] = 'eval-next'
    else:
        current['bindings']['d']['transcriptRef'] = 'eval-replaced'
    with patch.object(manual, 'apply', wraps=manual.apply) as spy:
        try:
            editor_probe.preview(rows, current, proposal)
        except ValueError as exc:
            results.append([str(exc), spy.call_count])
print(json.dumps(results))
            """], input=json.dumps(swapped["proposal"]).encode(), cwd=self.root, timeout=30)
            self.assertEqual(json.loads(observed), [["staleRevision", 0], ["staleTranscript", 0]])
            for filename in ("e01.ts", "history.ts", "captions.json"):
                (self.root / filename).write_bytes(git("show", f"{FRONTEND}:docs/frontend/m1/{filename}"))
            # Exercise the actual read-only E01 validator with a valid control and the previews.
            subprocess.run(["node", "--experimental-strip-types", "--input-type=module", "-e", """
                import {validateProject} from './e01.ts';
                import assert from 'node:assert/strict';
                import {readFileSync} from 'node:fs';
                const clips = [...'ajgdhi'].map((id,i) => ({
                    id, assetId:id, startUs:i*2000000, inUs:0, outUs:2000000
                }));
                const control = {projectId:'synthetic-E01', revision:'r1', clips};
                assert.equal(validateProject(control), control);
                for (const x of JSON.parse(readFileSync(0, 'utf8'))) {
                    assert.throws(() => validateProject(x), /保存的字幕与版本或原始片段不符/);
                    assert.throws(() => validateProject({...control, projectId:x.proposal.projectId}),
                                  /工程或选段顺序不符/);
                }
            """], input=json.dumps(report["examples"]).encode(), cwd=self.root, check=True, timeout=30)
            for example in report["examples"]:
                proposal = example["proposal"]
                replay = self.replay(proposal["inputId"], [proposal["answer"]], 3 if example["pending"] else 0)
                for field in ("before", "after", "pending", "status", "changes", "orderChanges"):
                    self.assertEqual(replay[field], example[field])
                for source in example["sources"]:
                    raw = invoke(self.root, "review", "--lookup", payload=source["ref"])
                    self.assertEqual(json.loads(raw)["text"], source["text"])
        finally:
            self.path.write_bytes(FIXTURE.read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
