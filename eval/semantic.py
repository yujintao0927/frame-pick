"""FP02/03 paired offline replay. Run at the evaluation repository root."""
import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

import order_diff
import score

REV = "3b9d8f5287c6b8e76bd7039d590e5112e80504f0"
POLARITY = "6caf0f40b465d2b62ba71dd50cab66da9b832d7c"
METHODS = ("B1", "guarded")
TIMEOUT = 30

# Only the pinned runtime modules and the input bytes are in the child directory.
CHILD = """
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
import director, shuffle
if sys.argv[2] == 'polarity':
    import polarity

for key, (data, brief, _) in director.read_inputs(Path('inputs.jsonl')).items():
    def emit(seq):
        ordered = {k: data[k] for k in seq}
        plan = shuffle.decide(ordered, brief)
        if sys.argv[2] == 'polarity':
            plan['polarity'] = polarity.decide(ordered, brief)
        print(json.dumps(dict(id=key, **plan)), flush=True)
    emit(tuple(data))
    if sys.argv[1] == 'permute':
        for seq in shuffle.orders(tuple(data)):
            emit(seq)
"""


def git(*args):
    return subprocess.check_output(["git", *args])


def blob(name, revision=REV):
    return git("show", f"{revision}:experiments/ai-director/{name}")


def verify(root, expected):
    manifest = (root / "freeze.json").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != expected:
        raise ValueError("freeze digest mismatch")
    meta = json.loads(manifest, object_pairs_hook=score.unique)
    if hashlib.sha256(Path(score.__file__).read_bytes()).hexdigest() != meta["scorerSHA256"]:
        raise ValueError("scorer mismatch")
    for name in ("generation/inputs.jsonl", "sealed/labels.jsonl", "sealed/risks.jsonl",
                 "sealed/groups.json", "sealed/protocol.md", "check.py"):
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != meta["files"][name]:
            raise ValueError(f"frozen file mismatch: {name}")


def generate(content, output, permute=False, polarity=False):
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "inputs.jsonl").write_bytes(content)
        for name in ("director.py", "shuffle.py", "e01.py", "clips.py"):
            source = blob(name)
            if polarity and source != blob(name, POLARITY):
                raise ValueError("baseline module drift")
            (work / name).write_bytes(source)
        if polarity:
            for name in ("polarity.py", "replay.py", "review.py"):
                (work / name).write_bytes(blob(name, POLARITY))
        with output.open("xb") as out, output.with_suffix(".stderr").open("xb") as err:
            subprocess.run([sys.executable, "-I", "-S", "-B", "-c", CHILD,
                            "permute" if permute else "original", "polarity" if polarity else "base"],
                           cwd=work, stdout=out, stderr=err, check=True, timeout=TIMEOUT)
    return [json.loads(line, object_pairs_hook=score.unique)
            for line in output.read_text(encoding="utf8").splitlines()]


def expand(inputs, labels, risks, plans, suite):
    """Keep every permutation for diagnosis. Don't count them as independent works."""
    data, keys, hazards = {}, {}, {}
    rows = {m: {} for m in METHODS}
    if plans and "polarity" in plans[0]:
        rows["polarity"] = {}
    seen = set()
    for plan in plans:
        key, seq = plan["id"], plan["input"]
        source = dict(inputs[key]["segments"])
        pair = (key, tuple(seq))
        if pair in seen or sorted(seq) != sorted(source):
            raise ValueError("duplicate or invalid permutation")
        seen.add(pair)
        original = seq == list(source)
        if suite == "E-shuffled" and original:
            continue
        if not original:
            if suite == "E":
                continue
            if suite not in ("debug", "E-shuffled"):
                raise ValueError("unexpected permutation")
        i = key if original else f"{key}/{len(data)}"
        data[i] = dict(inputs[key], id=i, segments=[[k, source[k]] for k in seq])
        keys[i] = dict(labels[key], id=i)
        if suite == "debug" and key == "repeat":
            keys[i]["before"] = [seq]
        if key in risks:
            hazards[i] = dict(risks[key], id=i)
        for method in rows:
            rows[method][i] = dict(id=i, **plan[method])
    expected = {"E-shuffled": 200, "debug": 28}.get(suite, len(inputs))
    if len(data) != expected or not all(
            (k, tuple(dict(v["segments"]))) in seen for k, v in inputs.items()):
        raise ValueError("incomplete paired replay")
    return data, keys, hazards, rows


def pair_counts(case, label):
    return order_diff.counts(list(order_diff.pair_states(case["candidate"], label)))


def diagnosis(case, label):
    """Count rows, separating explicit deletion from deferral and order errors."""
    row = case["candidate"]
    keep = set(label.get("keep", []))
    return dict(keepDropped=bool(keep.intersection(row["drop"])),
                keepHeld=any(keep.intersection(g) for g in row["review"]),
                extraReview=bool(row["review"] and not label.get("review")),
                missedConflict=any(e["type"] == "unresolved_conflict" for e in case["errors"]),
                orderInverted=bool(pair_counts(case, label)["inverted"]))


def grouped(report, labels, groups):
    cases = {c["id"]: c for c in report["cases"]}
    results = []
    for group in groups:
        statuses, choices, orders = [], [], []
        for variant in group["variants"]:
            key = variant["id"]
            case = cases[key]
            statuses.append(case["status"])
            roles = {k: i for i, k in enumerate(variant["roles"])}
            order = case["candidate"]["order"]
            alternatives = labels[key].get("oneOf", [])
            for ids in alternatives:
                selected = [k for k in order if k in ids]
                if len(selected) == 1:
                    roles[selected[0]] = min(roles[k] for k in ids)
            orders.append([roles[k] for k in order])
            if case["status"] != "fail" and alternatives:
                choices.append([variant["roles"].index(k) for ids in alternatives
                                for k in order if k in ids])
        results.append(dict(slice=group["slice"], statuses=statuses,
                            met="fail" not in statuses, split=len(set(statuses)) > 1,
                            orderChanged=any(o != orders[0] for o in orders),
                            legalSwitch=len(choices) == len(statuses)
                            and any(c != choices[0] for c in choices)))
    return results


def evaluate(output, suite, inputs, labels, risks, plans, groups=None, sequence=False):
    data, keys, hazards, rows = expand(inputs, labels, risks, plans, suite)
    reports = {}
    for method in rows:
        report = score.report(data, keys, hazards, rows[method])
        counts = Counter()
        pairs = Counter()
        for case in report["cases"]:
            case["diagnosis"] = diagnosis(case, keys[case["id"]])
            counts.update(case["diagnosis"])
            pairs.update(pair_counts(case, keys[case["id"]]))
        report["beforePairs"] = pairs
        report["rowCounts"] = counts
        if groups:
            report["groups"] = grouped(report, keys, groups)
            report["groupsMet"] = [sum(g["met"] for g in report["groups"]), len(groups)]
        reports[method] = report
        print(suite, method, "pass/pending/fail", report["passed"], report["pending"],
              report["failed"], dict(counts), report.get("groupsMet", ""))
    reports["comparison"] = score.compare(reports["B1"], reports["guarded"])
    if "polarity" in reports:
        reports["againstGuarded"] = score.compare(reports["guarded"], reports["polarity"])
    reports["inputs"] = data
    (output / f"{suite}.json").write_text(json.dumps(reports, ensure_ascii=False, indent=2),
                                          encoding="utf8")
    if sequence:
        order_diff.compare(output / (suite + "-sequence"), data, keys, hazards,
                           reports, rows.keys(), TIMEOUT, groups)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--polarity", action="store_true", help="also evaluate 6caf0f4")
    parser.add_argument("--sequence", action="store_true", help="audit e4dd26a on all three bases")
    parser.add_argument("--sealed", type=Path, help="local frozen evaluation directory")
    parser.add_argument("--sha256", help="pre-recorded freeze.json SHA-256")
    args = parser.parse_args()
    if args.sequence:
        args.polarity = True
    root = args.sealed
    if root:
        verify(root, args.sha256)
    elif args.sha256:
        parser.error("--sha256 requires --sealed")

    parent = Path(git("rev-parse", "--git-path", "private-evaluation").decode().strip())
    parent.mkdir(parents=True, exist_ok=True)
    output = Path(tempfile.mkdtemp(prefix="semantic-", dir=parent))
    print("Local evidence", output, flush=True)
    run = dict(commit=REV, python=sys.version, timeoutSeconds=TIMEOUT, retries=0,
               sequence=order_diff.REV if args.sequence else None,
               polarity=POLARITY if args.polarity else None,
               model=None, prompt=None, freeze=args.sha256,
               runnerSHA256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    (output / "run.json").write_text(json.dumps(run, indent=2), encoding="utf8")
    if root:
        path = root / "generation/inputs.jsonl"
        plans = generate(path.read_bytes(), output / "sealed.jsonl", polarity=args.polarity)
        hold = root / "sealed"
        evaluate(output, "sealed", score.read(path), score.read(hold / "labels.jsonl"),
                 score.read(hold / "risks.jsonl"), plans,
                 json.loads((hold / "groups.json").read_text(encoding="utf8")), args.sequence)
        return

    for suite, folder in (("E", score.ROOT), ("R", score.ROOT / "edge")):
        path = folder / "inputs.jsonl"
        plans = generate(path.read_bytes(), output / f"{suite}.jsonl", suite == "E", args.polarity)
        data = score.read(path), score.read(folder / "labels.jsonl")
        if suite == "E":
            risks = score.read(folder / "risks.jsonl")
            evaluate(output, "E", *data, risks, plans, sequence=args.sequence)
            evaluate(output, "E-shuffled", *data, risks, plans, sequence=args.sequence)
        else:
            evaluate(output, "R", *data, {}, plans, sequence=args.sequence)
    path = output / "shuffle-inputs.jsonl"
    path.write_bytes(blob(path.name))
    plans = generate(path.read_bytes(), output / "debug.jsonl", True, args.polarity)
    evaluate(output, "debug", score.read(path), score.read(score.ROOT / "shuffle-labels.jsonl"),
             {}, plans, sequence=args.sequence)


if __name__ == "__main__":
    main()
