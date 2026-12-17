"""Independent offline evaluation of the 44b3e2d semantic candidate.

The new boundary suite is frozen before the candidate runs. Only public inputs
and the local frozen suite are read; labels, risks and criteria never enter the
child process that runs the candidate or the baselines.
"""
import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

import order_diff
import score
import semantic

REV = "44b3e2dbda2c4728b522bb88e5bdb5b9913f3076"
TIMEOUT = 30
BASES = ("B1", "guarded", "polarity")
MODULES = ("director", "shuffle", "polarity", "sequence", "clips", "e01", "review", "replay", "semantics")
PROTOCOL = "semantics-boundary-v1"
FREEZE_FILES = ("inputs.jsonl", "labels.jsonl", "risks.jsonl", "criteria.json", "criteria.md")
STATUS_RANK = {"fail": 0, "pending": 1, "pass": 2}

CHILD = """
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / 'experiments/ai-director'))
import director, shuffle, polarity
base = sys.argv[1]
for key, (data, brief, _) in director.read_inputs(Path('inputs.jsonl')).items():
    frozen = shuffle.decide(data, brief)
    plan = polarity.decide(data, brief) if base == 'polarity' else frozen[base]
    print(json.dumps(dict(id=key, **plan), ensure_ascii=False), flush=True)
"""


def git(*args):
    return subprocess.check_output(["git", *args])


def verify(root, expected):
    manifest = (root / "freeze.json").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != expected:
        raise ValueError("freeze digest mismatch")
    meta = json.loads(manifest, object_pairs_hook=score.unique)
    if meta.get("protocol") != PROTOCOL:
        raise ValueError("freeze protocol mismatch")
    if hashlib.sha256(Path(score.__file__).read_bytes()).hexdigest() != meta.get("scorerSHA256"):
        raise ValueError("scorer mismatch")
    files = meta.get("files")
    if not isinstance(files, dict) or set(files) != set(FREEZE_FILES):
        raise ValueError("frozen manifest files")
    for name in FREEZE_FILES:
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != files[name]:
            raise ValueError(f"frozen file mismatch: {name}")


def _validate_label(label, ids, key):
    for field in ("keep", "drop"):
        if not set(label.get(field, [])) <= ids:
            raise ValueError(f"{key}: {field} ids")
    for pair in label.get("before", []):
        if (not isinstance(pair, list) or len(pair) != 2
                or any(not isinstance(s, str) for s in pair)
                or any(s not in ids for s in pair) or pair[0] == pair[1]):
            raise ValueError(f"{key}: before pair")
    for item in label.get("between", []):
        if (not isinstance(item, list) or len(item) != 3
                or item[0] not in ids or item[2] not in ids
                or not item[1] or not set(item[1]) <= ids):
            raise ValueError(f"{key}: between")
    for group in label.get("review", []):
        if not group or not set(group) <= ids:
            raise ValueError(f"{key}: review")


def load_suite(root):
    inputs, labels = score.read(root / "inputs.jsonl"), score.read(root / "labels.jsonl")
    risks = score.read(root / "risks.jsonl")
    criteria = json.loads((root / "criteria.json").read_text(encoding="utf8"),
                          object_pairs_hook=score.unique)
    if criteria.get("protocol") != PROTOCOL or not isinstance(criteria.get("cases"), dict):
        raise ValueError("criteria protocol")
    cases = criteria["cases"]
    if inputs.keys() != labels.keys() or inputs.keys() != cases.keys() or risks.keys() - inputs.keys():
        raise ValueError("inconsistent suite ids")
    for key, row in inputs.items():
        ids = {item[0] for item in row["segments"]}
        _validate_label(labels[key], ids, key)
        meta = cases[key]
        for name in ("both", "qualifier", "mustDrop"):
            if not set(meta.get(name, [])) <= ids:
                raise ValueError(f"{key}: criteria {name}")
        emphasis = meta.get("emphasis")
        if emphasis and (emphasis.get("full") not in ids or emphasis.get("echo") not in ids):
            raise ValueError(f"{key}: criteria emphasis")
        if meta.get("questionId") and meta["questionId"] not in ids:
            raise ValueError(f"{key}: criteria question")
        if meta.get("requiredReview"):
            for group in meta["requiredReview"]:
                if not group or not set(group) <= ids:
                    raise ValueError(f"{key}: criteria review")
    return dict(inputs=inputs, labels=labels, risks=risks, cases=cases,
                input_bytes=(root / "inputs.jsonl").read_bytes())


def sealed_suite(root, expected):
    semantic.verify(root, expected)
    path = root / "generation/inputs.jsonl"
    hold = root / "sealed"
    return dict(inputs=score.read(path), input_bytes=path.read_bytes(),
                labels=score.read(hold / "labels.jsonl"), risks=score.read(hold / "risks.jsonl"),
                groups=json.loads((hold / "groups.json").read_text(encoding="utf8"),
                                  object_pairs_hook=score.unique), cases={})


def public_suite(folder, names):
    inputs = score.read(folder / "inputs.jsonl")
    labels = score.read(folder / "labels.jsonl")
    risks = score.read(folder / "risks.jsonl") if "risks.jsonl" in names else {}
    cases = {key: {"category": "公开"} for key in inputs}
    return dict(inputs=inputs, labels=labels, risks=risks, cases=cases,
                input_bytes=(folder / "inputs.jsonl").read_bytes())


def run_command(cmd, cwd, stdout, stderr):
    with stdout.open("xb") as out, stderr.open("xb") as err:
        subprocess.run(cmd, cwd=cwd, check=True, timeout=TIMEOUT, stdout=out, stderr=err)


def run_suite(output, suite):
    output.mkdir(parents=True, exist_ok=False)
    plans = {"frozen": {}, "sequence": {}, "semantics": {}}
    audits = {}
    with tempfile.TemporaryDirectory() as tmp:
        runtime = Path(tmp) / "experiments/ai-director"
        runtime.mkdir(parents=True)
        for module in MODULES:
            (runtime / f"{module}.py").write_bytes(
                git("show", f"{REV}:experiments/ai-director/{module}.py"))
        (Path(tmp) / "inputs.jsonl").write_bytes(suite["input_bytes"])
        for base in BASES:
            cmds = {
                "frozen": [sys.executable, "-I", "-S", "-B", "-X", "utf8", "-c", CHILD, base],
                "sequence": [sys.executable, "-E", "-S", "-B", "-X", "utf8",
                             "experiments/ai-director/sequence.py",
                             "--inputs", "inputs.jsonl", "--base", base],
                "semantics": [sys.executable, "-E", "-S", "-B", "-X", "utf8",
                              "experiments/ai-director/semantics.py",
                              "--inputs", "inputs.jsonl", "--base", base],
            }
            for method, cmd in cmds.items():
                path = output / f"{method}-{base}.jsonl"
                run_command(cmd, tmp, path, output / f"{method}-{base}.stderr")
                rows = score.read(path)
                if rows.keys() != suite["inputs"].keys():
                    raise ValueError(f"incomplete {method} run")
                plans[method][base] = rows
            audit_path = output / f"semantics-{base}-audit.jsonl"
            run_command([*cmds["semantics"], "--audit"],
                        tmp, audit_path, output / f"semantics-{base}-audit.stderr")
            audit_rows = score.read(audit_path)
            if audit_rows.keys() != suite["inputs"].keys():
                raise ValueError("incomplete audit run")
            for key, row in audit_rows.items():
                if row.get("base") != base or any(
                    row.get(field) != {k: plans[method][base][key][k] for k in ("order", "drop", "review")}
                    for field, method in (("before", "frozen"), ("plan", "semantics"))
                ):
                    raise ValueError("candidate audit mismatch")
            audits[base] = {
                key: dict(released=row.get("released", []),
                          edgeCount=len(row.get("edges", [])),
                          uncertainCount=len(row.get("uncertain", [])))
                for key, row in audit_rows.items()
            }
    return plans, audits


def pair_counts(row, label):
    return order_diff.counts(list(order_diff.pair_states(row, label)))


def feature_row(case, label, meta):
    candidate = case["candidate"]
    order, drop, review = (candidate[k] for k in ("order", "drop", "review"))
    positions = {key: i for i, key in enumerate(order)}
    dropped = set(drop)
    held = {key for group in review for key in group}
    review_sets = [set(group) for group in review]
    expected_groups = [set(group) for group in label.get("review", [])]
    expected_members = set().union(*expected_groups) if expected_groups else set()
    keep = label.get("keep", [])
    drop_expected = label.get("drop", [])
    keep_dropped = sorted(key for key in keep if key in dropped)
    keep_held = sorted(key for key in keep if key in held)
    forbidden = sorted(key for key in drop_expected if key in positions)
    missed = sorted(sorted(group) for group in expected_groups if group not in review_sets)
    extra_groups = sorted(sorted(group) for group in review_sets if group not in expected_groups)
    extra_segments = sorted(held - expected_members)
    both = meta.get("both", [])
    # A missed review with all members kept is not a unilateral choice.
    observed = expected_groups + ([set(both)] if both else [])
    wrong_side = sum(bool(group.intersection(positions) and group & dropped)
                     for group in observed)
    emphasis = meta.get("emphasis")
    question_id = meta.get("questionId")
    qualifier = meta.get("qualifier", [])
    must_drop = meta.get("mustDrop", [])
    between = label.get("between", [])
    between_ok = len(between) - sum(e["type"] == "between" for e in case["errors"])
    one_of = label.get("oneOf", [])
    one_of_ok = sum(1 for group in one_of
                    if sum(s in positions for s in group) == 1)
    return dict(
        id=case["id"], category=meta.get("category", ""), status=case["status"],
        errorTypes=dict(Counter(error["type"] for error in case["errors"])),
        pendingCount=len(case["pending"]),
        keepTotal=len(keep), keepHit=sum(s in positions for s in keep),
        keepDropped=len(keep_dropped), keepDroppedRow=bool(keep_dropped),
        keepHeld=len(keep_held), keepHeldRow=bool(keep_held),
        dropTotal=len(drop_expected), forbiddenSelected=len(forbidden),
        forbiddenSelectedRow=bool(forbidden),
        forbiddenDropped=sum(s in dropped for s in drop_expected),
        reviewExpected=len(expected_groups), reviewMatched=len(expected_groups) - len(missed),
        missedReviewGroups=len(missed), missedReviewRow=bool(missed),
        extraReviewGroups=len(extra_groups), extraReviewSegments=len(extra_segments),
        extraReviewRow=bool(extra_segments),
        oneOfTotal=len(one_of), oneOfOk=one_of_ok,
        betweenTotal=len(between), betweenOk=between_ok,
        sideTotal=len(observed), wrongSide=wrong_side,
        pairs=pair_counts(candidate, label),
        bothTotal=int(bool(both)), bothOk=int(bool(both) and all(s in positions for s in both)),
        emphasisTotal=int(bool(emphasis)), emphasisOk=int(bool(emphasis) and
            emphasis["full"] in positions and emphasis["echo"] in positions
            and positions[emphasis["full"]] < positions[emphasis["echo"]]),
        questionTotal=int(bool(question_id)), questionKept=int(bool(question_id) and question_id in positions),
        questionHeld=int(bool(question_id) and question_id in held),
        qualifierTotal=int(bool(qualifier)),
        qualifierOk=int(bool(qualifier) and all(s in positions for s in qualifier)),
        mustDropTotal=int(bool(must_drop)),
        mustDropOk=int(bool(must_drop) and all(s in dropped for s in must_drop)),
    )


SUM_FIELDS = (
    "keepTotal", "keepHit", "keepDropped", "keepDroppedRow", "keepHeld", "keepHeldRow",
    "dropTotal", "forbiddenSelected", "forbiddenSelectedRow", "forbiddenDropped",
    "reviewExpected", "reviewMatched", "missedReviewGroups", "missedReviewRow",
    "extraReviewGroups", "extraReviewSegments", "extraReviewRow", "oneOfTotal", "oneOfOk",
    "betweenTotal", "betweenOk", "bothTotal", "bothOk", "emphasisTotal", "emphasisOk",
    "questionTotal", "questionKept", "questionHeld", "qualifierTotal", "qualifierOk",
    "mustDropTotal", "mustDropOk", "sideTotal", "wrongSide",
)


def aggregate(rows):
    result = dict(n=len(rows),
                  passed=sum(row["status"] == "pass" for row in rows),
                  pending=sum(row["status"] == "pending" for row in rows),
                  failed=sum(row["status"] == "fail" for row in rows))
    for field in SUM_FIELDS:
        result[field] = sum(row.get(field, 0) for row in rows)
    pairs = Counter()
    for row in rows:
        pairs.update(row["pairs"])
    result["beforePairs"] = dict(pairs)
    result["beforeRows"] = sum(row["pairs"]["inverted"] > 0 for row in rows)
    result["beforeHeldRows"] = sum(row["pairs"]["held"] > 0 for row in rows)
    result["beforeMissingRows"] = sum(row["pairs"]["missing"] > 0 for row in rows)
    errors = Counter()
    for row in rows:
        errors.update(row["errorTypes"])
    result["errorTypes"] = dict(errors)
    return result


def summarize(report, labels, cases):
    rows = [feature_row(case, labels[case["id"]], cases.get(case["id"], {}))
            for case in report["cases"]]
    by_category = defaultdict(list)
    for row in rows:
        by_category[row["category"]].append(row)
    return dict(overall=aggregate(rows),
                byCategory={name: aggregate(items) for name, items in by_category.items()},
                cases=rows)


def compare_reports(before_report, after_report, labels):
    old = {case["id"]: case for case in before_report["cases"]}
    new = {case["id"]: case for case in after_report["cases"]}
    if old.keys() != new.keys():
        raise ValueError("comparison requires the same cases")
    comparator = score.compare(before_report, after_report)
    comparator_changed = {row["id"] for row in comparator["changes"]}
    comparator_regressed = set(comparator["regressions"])
    transitions = Counter()
    changes = []
    totals = Counter()
    for key, old_case in old.items():
        new_case = new[key]
        label = labels[key]
        x = list(order_diff.pair_states(old_case["candidate"], label))
        y = list(order_diff.pair_states(new_case["candidate"], label))
        transitions.update(zip(x, y, strict=True))
        fixed = sum(a == "inverted" and b == "forward" for a, b in zip(x, y))
        new_inverted = sum(a != "inverted" and b == "inverted" for a, b in zip(x, y))
        remaining = sum(a == "inverted" and b == "inverted" for a, b in zip(x, y))
        released = sum(a in ("held", "missing") and b == "forward" for a, b in zip(x, y))
        lost = sum(a == "forward" and b in ("held", "missing") for a, b in zip(x, y))
        errors_a = Counter(json.dumps(error, sort_keys=True) for error in old_case["errors"])
        errors_b = Counter(json.dumps(error, sort_keys=True) for error in new_case["errors"])
        added = [json.loads(item) for item in (errors_b - errors_a).elements()]
        removed = [json.loads(item) for item in (errors_a - errors_b).elements()]
        same_status = old_case["status"] == new_case["status"]
        changed = order_diff.partition(old_case["candidate"]) != order_diff.partition(new_case["candidate"])
        delta = dict(
            id=key, statusBefore=old_case["status"], statusAfter=new_case["status"],
            fixed=fixed, new=new_inverted, remaining=remaining,
            releasedToForward=released, lostFromForward=lost,
            partitionChanged=changed,
            orderChanged=old_case["candidate"]["order"] != new_case["candidate"]["order"],
            addedErrors=added, removedErrors=removed,
            comparatorChanged=key in comparator_changed,
            comparatorRegression=key in comparator_regressed,
            sameStatus=same_status,
            fixedSameStatusMissed=(fixed > 0 and same_status
                                   and key not in comparator_changed
                                   and key not in comparator_regressed),
            newHiddenByCompare=(new_inverted > 0 and key not in comparator_changed
                                and key not in comparator_regressed),
        )
        changes.append(delta)
        totals.update(
            fixed=fixed, new=new_inverted, remaining=remaining,
            releasedToForward=released, lostFromForward=lost,
            partitionChanged=int(changed), orderChanged=int(delta["orderChanged"]),
            newErrorRows=int(bool(added)), fewerErrorRows=int(bool(removed)),
            statusRegressed=int(STATUS_RANK[new_case["status"]] < STATUS_RANK[old_case["status"]]),
            statusImproved=int(STATUS_RANK[new_case["status"]] > STATUS_RANK[old_case["status"]]),
            fixedSameStatusRows=int(fixed > 0 and same_status),
            fixedSameStatusMissed=int(delta["fixedSameStatusMissed"]),
            newErrorRowsHiddenByCompare=int(delta["newHiddenByCompare"]),
        )
    totals.update(comparatorChanges=len(comparator["changes"]),
                  comparatorRegressions=len(comparator["regressions"]))
    return dict(summary=totals,
                transitions={f"{a}->{b}": count for (a, b), count in sorted(transitions.items())},
                comparator=comparator, deltas=changes)


def evaluate_suite(output, name, suite):
    plans, audits = run_suite(output / name, suite)
    report = {}
    for base in BASES:
        frozen = score.report(suite["inputs"], suite["labels"], suite["risks"],
                              plans["frozen"][base])
        sequence = score.report(suite["inputs"], suite["labels"], suite["risks"],
                                plans["sequence"][base])
        semantics = score.report(suite["inputs"], suite["labels"], suite["risks"],
                                 plans["semantics"][base])
        summaries = {}
        for method, result in (("frozen", frozen), ("sequence", sequence), ("semantics", semantics)):
            summaries[method] = summarize(result, suite["labels"], suite["cases"])
            if "groups" in suite:
                summaries[method]["groups"] = semantic.grouped(result, suite["labels"], suite["groups"])
        report[base] = dict(
            baseline=summaries,
            versusFrozen=compare_reports(frozen, semantics, suite["labels"]),
            versusSequence=compare_reports(sequence, semantics, suite["labels"]),
            candidateAudit=audits[base],
            plans={method: plans[method][base] for method in ("frozen", "sequence", "semantics")},
        )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    local = parser.add_mutually_exclusive_group()
    local.add_argument("--frozen", type=Path, help="local frozen boundary suite directory")
    local.add_argument("--sealed", type=Path, help="main-only local replay of the original sealed suite")
    parser.add_argument("--sha256", help="pre-recorded freeze.json SHA-256")
    parser.add_argument("--public", action="store_true", help="also evaluate public E and R inputs")
    parser.add_argument("--out", type=Path, help="local evidence output directory")
    args = parser.parse_args()
    if not (args.frozen or args.sealed or args.public):
        parser.error("supply --frozen, --sealed or --public")
    if bool(args.frozen or args.sealed) != bool(args.sha256):
        parser.error("a local suite and --sha256 must be supplied together")
    suites = []
    if args.sealed:
        if args.out or args.public:
            parser.error("--sealed uses a separate local evidence directory")
        suites.append(("sealed", sealed_suite(args.sealed, args.sha256)))
    if args.frozen:
        verify(args.frozen, args.sha256)
        suites.append(("boundary", load_suite(args.frozen)))
    if args.out:
        output = args.out
        output.mkdir(parents=True, exist_ok=False)
    else:
        parent = Path(git("rev-parse", "--git-path", "private-evaluation").decode().strip())
        parent.mkdir(parents=True, exist_ok=True)
        output = Path(tempfile.mkdtemp(prefix="semantics-", dir=parent))
    print("Local evidence", output, flush=True)
    run = dict(candidate=REV, python=sys.version, timeoutSeconds=TIMEOUT, retries=0,
               freeze=args.sha256, scorerSHA256=hashlib.sha256(Path(score.__file__).read_bytes()).hexdigest(),
               runnerSHA256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               suites=[])
    (output / "run.json").write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf8")
    if args.public:
        root = score.ROOT
        suites.append(("E", public_suite(root, ("inputs.jsonl", "labels.jsonl", "risks.jsonl"))))
        edge = root / "edge"
        suites.append(("R", public_suite(edge, ("inputs.jsonl", "labels.jsonl"))))
    for name, suite in suites:
        report = evaluate_suite(output, name, suite)
        run["suites"].append(name)
        (output / f"{name}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                             encoding="utf8")
        for base in BASES:
            summary = report[base]["baseline"]["semantics"]["overall"]
            vs_seq = report[base]["versusSequence"]["summary"]
            print(name, base, "semantics", summary["passed"], summary["pending"], summary["failed"],
                  "vsSequence", dict(vs_seq))
    (output / "run.json").write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
