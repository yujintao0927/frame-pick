"""Independent offline multi-round acceptance. Run from the repository root."""
import hashlib
import itertools
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import score
from manual_check import FIXTURE, MODULES, answer, git, invoke

BASE = "055e54d5418a0c856fa5a45ea582f6a740aa800c"
SESSION = "adb619e8e01af66fdae7bcdcae79842f2dbfdc03"
FRONT = "54d6c983e9122dbb398bfc0bd938a11879faf0b1"
EXPECTED = "05d1f9e0e5a7996cf13bbe7249ad491896eca22821437c4c59a7d852576cff77"


def goal(row, order, result):
    key = row["id"]
    label = dict(id=key, keep=order, drop=sorted(dict(row["segments"]).keys() - set(order)),
                 before=[list(pair) for pair in zip(order, order[1:])])
    report = score.report({key: row}, {key: label}, {}, {key: dict(id=key, **result["after"])})
    return report["cases"][0]["status"] == "pass"


def isolated(root, code, data):
    prefix = "import sys,json\nsys.path.insert(0,'experiments/ai-director')\n"
    raw = subprocess.check_output([sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", prefix + code],
                                  cwd=root, input=json.dumps(data).encode(), timeout=30)
    return json.loads(raw)


def sessions(root, traces):
    return isolated(root, """
import director, session_probe as probe
rows = director.read_inputs(director.INPUT)
output = []
for key, events in json.load(sys.stdin):
    head = dict(projectId="synthetic", revision="same", bindings={
        k: dict(assetId=k, clipId=None, transcriptRef="t-"+k) for k in rows[key][0]})
    session = probe.Session(rows, head, key)
    tickets, path = [], []
    for event in events:
        error = None
        try:
            if isinstance(event, int):
                session.finish(tickets[event])
            else:
                tickets.append(session.start(session.action(*event)))
        except ValueError as exc:
            error = str(exc)
        path.append([error, session.snapshot()])
    output.append(path)
print(json.dumps(output))
""", traces)


class Rounds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = FIXTURE.with_name("rounds.json").read_bytes().replace(b"\r\n", b"\n")
        if hashlib.sha256(raw).hexdigest() != EXPECTED:
            raise ValueError("round criteria changed")
        spec = json.loads(raw, object_pairs_hook=score.unique)
        cls.targets = spec["regression"].copy()
        original = score.read(FIXTURE)
        cls.rows = {key: original[key] for key in cls.targets}
        for row in spec["independent"]:
            cls.targets[row["id"]] = row.pop("target")
            cls.rows[row["id"]] = row
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.root = Path(temp.name)
        runtime = cls.root / "experiments/ai-director"
        runtime.mkdir(parents=True)
        for name in (*MODULES, "manual", "editor_probe"):
            (runtime / f"{name}.py").write_bytes(git("show", f"{BASE}:experiments/ai-director/{name}.py"))
        (cls.root / "eval").mkdir()
        (cls.root / "eval/inputs.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in cls.rows.values()), encoding="utf8")
        cls.states = {key: cls.replay(key, [], 3) for key in cls.rows}
        cls.next_root = cls.root / "candidate"
        newer = cls.next_root / "experiments/ai-director"
        newer.mkdir(parents=True)
        for name in (*MODULES, "manual", "editor_probe", "session_probe"):
            content = git("show", f"{SESSION}:experiments/ai-director/{name}.py")
            if name in (*MODULES, "manual") and content != (runtime / f"{name}.py").read_bytes():
                raise ValueError(f"recheck reachability for changed module {name}")
            (newer / f"{name}.py").write_bytes(content)
        (cls.next_root / "eval").mkdir()
        (cls.next_root / "eval/inputs.jsonl").write_bytes((cls.root / "eval/inputs.jsonl").read_bytes())

    @classmethod
    def replay(cls, key, batch, code=0, reason=None):
        raw = invoke(cls.root, "manual", "--inputs", "eval/inputs.jsonl", "--case", key, "--stdin",
                     payload=batch, code=code, reason=reason)
        return json.loads(raw) if raw else None

    def solved(self, key, response):
        self.assertEqual(response["status"], "replayed")
        self.assertEqual(response["pending"], [])
        self.assertTrue(goal(self.rows[key], self.targets[key], response))

    def test_pending(self):
        for key, state in self.states.items():
            ids = [c["caseId"] for c in state["cases"]]
            self.assertTrue(ids)
            deferred = self.replay(key, [answer(state, i, "defer") for i in ids], 3)
            for result in (state, deferred):
                self.assertEqual(result["after"], state["before"])
                self.assertEqual(result["pending"], ids)
                self.assertEqual(result["status"], "needsReview")
        print("initial and deferred pending", len(self.states), sum(len(s["cases"]) for s in self.states.values()))

    def test_order_reachability(self):
        # Every round replaces the whole batch. For order-only cases a missing
        # or deferred answer stays pending, so enumerate all terminal choices.
        for key in ("M06", "M08", "N01", "N03"):
            state = self.states[key]
            options = []
            for c in state["cases"]:
                self.assertEqual(c["kind"], "order")
                self.assertCountEqual(c["allowed"], ["keepAll", "reorder", "defer"])
                ids = [r["segmentId"] for r in c["refs"]]
                self.assertEqual(len(ids), 2)
                options.append([answer(state, c["caseId"], "keepAll", ids),
                                answer(state, c["caseId"], "reorder", ids[::-1])])
            accepted = correct = rejected = 0
            for batch in itertools.product(*options):
                swaps = [a for a in batch if a["choice"] == "reorder"]
                if len(swaps) > 1:
                    self.replay(key, batch, 2, "overlappingLocalCases")
                    rejected += 1
                elif swaps and len(options) == 3 and swaps[0] == options[1][1]:
                    self.replay(key, batch, 2, "conflictingLocalOrder")
                    rejected += 1
                else:
                    result = self.replay(key, batch)
                    self.assertEqual(result["pending"], [])
                    accepted += 1
                    correct += goal(self.rows[key], self.targets[key], result)
            print(key, "terminal accepted/rejected/correct", accepted, rejected, correct)
            self.assertEqual((accepted, rejected), (3, 5) if key in ("M06", "N03") else (2, 0))
            self.assertEqual(correct, int(key == "N01"))

    def test_shared_withdrawal(self):
        s = self.states["M06"]
        swap = answer(s, "order:c+a", "reorder", ["a", "c"])
        partial = self.replay("M06", [swap], 3)
        self.assertTrue(goal(self.rows["M06"], self.targets["M06"], partial))
        self.assertEqual(partial["pending"], ["order:c+b", "order:b+a"])
        other = answer(s, "order:b+a", "reorder", ["a", "b"])
        self.replay("M06", [swap, other], 2, "overlappingLocalCases")
        self.assertEqual(self.replay("M06", [], 3), s)
        revised = self.replay("M06", [other], 3)
        self.assertEqual(revised["after"]["order"], ["c", "a", "b"])
        self.assertEqual(revised["pending"], ["order:c+b", "order:c+a"])

    def test_disjoint_interleaving(self):
        s = self.states["N04"]
        old = answer(s, "review:a+b", "select", ["a"], "boat")
        new = answer(s, "review:a+b", "select", ["b"], "boat")
        right = answer(s, "review:c+d", "select", ["c"], "bus")
        keep = answer(s, "order:boat+bus", "keepAll", ["boat", "bus"])
        for first, second in ((old, right), (right, old)):
            self.assertEqual(len(self.replay("N04", [first], 3)["pending"]), 2)
            initial = self.replay("N04", [first, second, keep])
            self.assertEqual(initial["after"]["order"], ["boat", "a", "bus", "c"])
            removed = self.replay("N04", [right, keep], 3)
            self.assertEqual(removed["after"], dict(order=["boat", "bus", "c"],
                                                  drop=["d"], review=[["a", "b"]]))
            self.assertEqual(removed["pending"], ["review:a+b"])
            self.replay("N04", [first, second, keep, new], 2, "unknownOrRepeatedGroup")
            updated = self.replay("N04", [new if a == old else a for a in (first, second, keep)])
            self.solved("N04", updated)
            self.assertEqual(set(updated["after"]["drop"]), {"a", "d"})

    def test_same_head_unprotected(self):
        s = self.states["N02"]
        old, new = [answer(s, "review:red+blue", "select", [member]) for member in ("red", "blue")]
        initial = self.replay("N02", [old])
        self.assertEqual(self.replay("N02", [], 3), s)
        self.solved("N02", self.replay("N02", [new]))
        # The actual preview API has no receiver or epoch. A last-response-wins
        # consumer below is a negative control, not a claim about the editor.
        outputs = isolated(self.root, """
import director, editor_probe
rows = director.read_inputs(director.INPUT)
head = dict(projectId="synthetic", revision="same", bindings={
    k: dict(assetId=k, clipId=None, transcriptRef="t-"+k) for k in rows["N02"][0]})
print(json.dumps([editor_probe.preview(rows, head, dict(
    inputId="N02", projectId=head["projectId"], baseRevision=head["revision"],
    bindings=head["bindings"], answer=a)) for a in json.load(sys.stdin)]))
""", [old, new, old, old])
        self.assertEqual(outputs[0], outputs[2])
        self.assertEqual(outputs[0], outputs[3])
        self.assertEqual(outputs[0]["after"], initial["after"])
        self.assertEqual(outputs[1]["after"]["order"], ["blue"])
        latest = [s["after"], outputs[1]["after"], outputs[3]["after"]]
        changed = [current != outputs[0]["after"] for current in latest]
        self.assertEqual(changed, [True, True, False])
        print("unguarded simulation: late accepted 3, changed content 2, same content 1")

    def test_same_revision_arrival_orders(self):
        group = "review:red+blue"
        a, b, undo = [group, "select", "red"], [group, "select", "blue"], [group, "withdraw"]
        traces, checks = [], []
        for actions, expected in (([a, undo], []), ([a, b], ["blue"]), ([a, undo, a], ["red"])):
            for order in itertools.permutations(range(len(actions))):
                traces.append(["N02", actions + list(order)])
                checks.append((order, expected))
        late = accepted = 0
        for path, (order, expected) in zip(sessions(self.next_root, traces), checks, strict=True):
            self.assertTrue(all(err is None for err, _ in path[:len(order)]))
            last = self.states["N02"]["after"]
            for idx, (error, snap) in zip(order, path[len(order):], strict=True):
                if idx == len(order)-1:
                    self.assertIsNone(error)
                    self.assertEqual(snap["after"]["order"], expected)
                    self.assertEqual(snap["pending"], [] if expected else [group])
                    if expected == ["blue"]:
                        self.solved("N02", snap)
                    last = snap["after"]
                    accepted += 1
                else:
                    self.assertEqual(error, "staleResult")
                    self.assertEqual(snap, path[len(order)+order.index(idx)-1][1])
                    self.assertEqual(snap["after"], last)
                    late += 1
        self.assertEqual((accepted, late), (10, 16))
        print("session current accepted / late rejected / overwritten", accepted, late, 0)

    def test_session_interleavings(self):
        left = ["review:a+b", "select", "b"]
        right = ["review:c+d", "select", "c"]
        traces = [
            ["N01", [["order:back+front", "reorder"], 0]],
            ["M06", [["order:c+a", "reorder"], 0, ["order:c+a", "withdraw"],
                     ["order:b+a", "reorder"], 2, 1]],
            ["M08", [["order:x+y", "select", "y"]]],
            ["N04", [left, 0, right]],
            ["N04", [right, 0, left]],
        ]
        simple, shared, missing, *disjoint = sessions(self.next_root, traces)
        self.assertIsNone(simple[-1][0])
        self.solved("N01", simple[-1][1])
        self.assertEqual([e for e, _ in shared], [None]*5 + ["staleResult"])
        self.assertEqual(shared[1][1]["pending"], ["order:c+b", "order:b+a"])
        self.assertEqual(shared[-1][1], shared[-2][1])
        self.assertEqual(shared[-1][1]["after"]["order"], ["c", "a", "b"])
        self.assertEqual(shared[-1][1]["pending"], ["order:c+b", "order:c+a"])
        self.assertEqual(missing[0][0], "invalidChoice")
        for path in disjoint:
            self.assertEqual([e for e, _ in path], [None, None, "ambiguousInsertionOrder"])
            self.assertEqual(path[-1][1], path[1][1])
        self.assertEqual(disjoint[0][1][1]["after"]["order"], ["boat", "bus", "b"])
        print("session: two independent groups collide in both arrival orders")

    def test_anchor_limit(self):
        groups = [("review:a+b", "a", "b"), ("review:c+d", "c", "d")]
        choices = [[[g, "keepAll"], [g, "select", a], [g, "select", b]] for g, a, b in groups]
        traces = [["N04", [one, 0, two]] for pair in itertools.product(*choices)
                  for one, two in (pair, pair[::-1])]
        paths = sessions(self.next_root, traces)
        self.assertEqual(len(paths), 18)
        for path in paths:
            self.assertEqual([e for e, _ in path], [None, None, "ambiguousInsertionOrder"])
            self.assertEqual(path[1][1], path[2][1])
        print("session anchor collisions", len(paths))

    def test_frontend_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for filename in ("manual.ts", "manual.bceb966.json", "heads.4ddcd72.json"):
                (root / filename).write_bytes(git("show", f"{FRONT}:docs/frontend/m1/{filename}"))
            raw = subprocess.check_output(["node", "--experimental-strip-types", "--input-type=module", "-e", """
import {initialHead, optionsFor, readDraft, previewOrder} from './manual.ts';
import samples from './manual.bceb966.json' with {type:'json'};
import assert from 'node:assert/strict';
const results = [];
for (const sample of samples) {
  let batches = [[]];
  const head = initialHead(sample);
  for (const item of sample.cases) {
    const options = optionsFor(sample,item);
    for (const answer of options) {
      const draft = {head,generation:1,answer};
      assert.deepEqual(readDraft(sample,item,1,draft,head),answer);
      assert.equal(readDraft(sample,item,2,draft,head),undefined);
      assert.equal(readDraft(sample,item,1,draft,{...head,revision:'changed'}),undefined);
    }
    batches = batches.flatMap(batch => [batch,...options.map(x => [...batch,x])]);
  }
  for (const batch of batches)
    results.push([sample.id,batch,previewOrder(sample,batch) ?? null]);
}
console.log(JSON.stringify(results));
            """], cwd=root, timeout=30)
        batches = json.loads(raw)
        public = self.root / "public.jsonl"
        public.write_bytes((score.ROOT / "inputs.jsonl").read_bytes())
        actual = isolated(self.root, """
import manual, director
from pathlib import Path
rows = director.read_inputs(Path("public.jsonl"))
answers = []
for key, batch in json.load(sys.stdin):
    try:
        answers.append(manual.run(rows, key, batch)["after"]["order"])
    except ValueError as exc:
        if str(exc) not in ("overlappingLocalCases", "conflictingLocalOrder"):
            raise
        answers.append(None)
print(json.dumps(answers))
""", [[key, batch] for key, batch, _ in batches])
        self.assertEqual(actual, [order for _, _, order in batches])
        self.assertEqual((len(actual), actual.count(None)), (21, 2))
        print("frontend synchronous order/rejection matches", len(actual))


if __name__ == "__main__":
    unittest.main(verbosity=2)
