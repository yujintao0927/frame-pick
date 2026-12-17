"""Ordering-only audit of a fixed whole-segment selection."""
import io
import json
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter
from pathlib import Path

import score

REV = "e4dd26a8721a35c86d43129193b1edbd9146d024"


def partition(row):
    return (sorted(row["order"]), sorted(row["drop"]),
            sorted(sorted(group) for group in row["review"]))


def pair_states(row, label):
    positions = {k: i for i, k in enumerate(row["order"])}
    held = {k for group in row["review"] for k in group}
    for a, b in label.get("before", []):
        if a in held or b in held:
            yield "held"
        elif a not in positions or b not in positions:
            yield "missing"
        else:
            yield "forward" if positions[a] < positions[b] else "inverted"


def counts(states):
    return {k: states.count(k) for k in ("forward", "inverted", "held", "missing")}


def change(old, new, label):
    a, b = old["candidate"], new["candidate"]
    x, y = (list(pair_states(row, label)) for row in (a, b))
    transitions = Counter(zip(x, y, strict=True))
    changed = partition(a) != partition(b)
    held_a, held_b = ({k for g in row["review"] for k in g} for row in (a, b))
    errors_a, errors_b = (Counter(json.dumps(e, sort_keys=True) for e in case["errors"])
                          for case in (old, new))
    return dict(id=old["id"], statusBefore=old["status"], statusAfter=new["status"],
                before=counts(x), after=counts(y),
                fixed=0 if changed else transitions["inverted", "forward"],
                remaining=0 if changed else transitions["inverted", "inverted"],
                new=0 if changed else transitions["forward", "inverted"],
                partitionChanged=changed, orderChanged=a["order"] != b["order"],
                heldAdded=sorted(held_b - held_a), heldRemoved=sorted(held_a - held_b),
                reviewRowDelta=int(bool(b["review"])) - int(bool(a["review"])),
                reviewDelta=len(b["review"]) - len(a["review"]),
                addedErrors=[json.loads(e) for e in (errors_b - errors_a).elements()],
                removedErrors=[json.loads(e) for e in (errors_a - errors_b).elements()])


def generate(output, data, methods, timeout):
    # Fixed Git tree. The only evaluation data copied into the process is the input.
    archive = subprocess.check_output(["git", "archive", "--format=zip", REV, "experiments/ai-director"])
    with tempfile.TemporaryDirectory() as tmp:
        with zipfile.ZipFile(io.BytesIO(archive)) as source:
            source.extractall(tmp)
        path = Path(tmp) / "inputs.jsonl"
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in data.values()),
                        encoding="utf8")
        for method in methods:
            cmd = [sys.executable, "-B", "-X", "utf8", "experiments/ai-director/sequence.py",
                   "--inputs", path.name, "--base", method]
            for mode in ("plan", "audit"):
                result = output / f"{method}-{mode}.jsonl"
                with result.open("xb") as out, result.with_suffix(".stderr").open("xb") as err:
                    subprocess.run(cmd + (["--audit"] if mode == "audit" else []), cwd=tmp,
                                   check=True, timeout=timeout, stdout=out, stderr=err)
                rows = score.read(result)
                if rows.keys() != data.keys():
                    raise ValueError("incomplete order run")
                if mode == "plan":
                    plans = rows
            yield method, plans, rows


def compare(output, data, labels, risks, reports, methods, timeout, groups):
    output.mkdir()
    for method, plans, audits in generate(output, data, methods, timeout):
        base = reports[method]
        after = score.report(data, labels, risks, plans)
        frozen = score.compare(base, after)
        comparator_changed = {row["id"] for row in frozen["changes"]}
        comparator_regressed = set(frozen["regressions"])
        changes = []
        totals, before_pairs, after_pairs = Counter(), Counter(), Counter()
        for old, new in zip(base["cases"], after["cases"], strict=True):
            key = old["id"]
            audit = audits[key]
            if (audit["base"] != method or audit["before"] != old["candidate"]["order"]
                    or plans[key] != dict(id=key, **audit["plan"])):
                raise ValueError("baseline or audit mismatch")
            delta = change(old, new, labels[key])
            uncertain = {frozenset(item["pair"]) for item in audit["uncertain"]}
            delta["uncertain"] = [pair for pair in labels[key].get("before", [])
                                  if frozenset(pair) in uncertain]
            delta["sameStatus"] = delta["statusBefore"] == delta["statusAfter"]
            delta["comparatorChanged"] = key in comparator_changed
            delta["comparatorRegression"] = key in comparator_regressed
            missed = (delta["fixed"] > 0 and delta["sameStatus"]
                      and not delta["comparatorChanged"] and not delta["comparatorRegression"])
            delta["fixedSameStatusMissed"] = missed
            delta["newHiddenByCompare"] = (delta["new"] > 0
                                           and not delta["comparatorChanged"]
                                           and not delta["comparatorRegression"])
            changes.append(delta)
            before_pairs.update(delta["before"])
            after_pairs.update(delta["after"])
            totals.update(dict(fixed=delta["fixed"], new=delta["new"], remaining=delta["remaining"],
                               partitionChanged=delta["partitionChanged"],
                               orderChanged=delta["orderChanged"],
                               reviewRowDelta=delta["reviewRowDelta"],
                               beforeRows=bool(delta["before"]["inverted"]),
                               afterRows=bool(delta["after"]["inverted"]),
                               beforeHeldRows=bool(delta["before"]["held"]),
                               afterHeldRows=bool(delta["after"]["held"]),
                               beforeMissingRows=bool(delta["before"]["missing"]),
                               afterMissingRows=bool(delta["after"]["missing"]),
                               newErrorRows=bool(delta["addedErrors"]),
                               fewerErrorRows=bool(delta["removedErrors"]),
                               uncertainRows=bool(delta["uncertain"]),
                               allUncertainRows=bool(uncertain),
                               uncertainPairs=len(delta["uncertain"]),
                               allUncertainPairs=len(uncertain),
                               comparatorChangedRows=delta["comparatorChanged"],
                               comparatorRegressedRows=delta["comparatorRegression"],
                               fixedSameStatusRows=delta["fixed"] > 0 and delta["sameStatus"],
                               fixedSameStatusMissed=missed,
                               newHiddenByCompare=delta["newHiddenByCompare"],
                               reviewDelta=delta["reviewDelta"]))
        totals.update(comparatorChanges=len(frozen["changes"]),
                      comparatorRegressions=len(frozen["regressions"]))
        report = dict(comparator=frozen, summary=totals, beforePairs=before_pairs,
                      afterPairs=after_pairs, deltas=changes, result=after)
        if groups:
            report["axes"] = axes(groups, base, after)
        (output / f"{method}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                                encoding="utf8")
        print(output.name, method, "pass/pending/fail", after["passed"], after["pending"],
              after["failed"], dict(totals))
        if totals["partitionChanged"]:
            raise ValueError("ordering changed selection, drop or review membership")


def axes(groups, before, after):
    result = []
    for report in (before, after):
        records = {row["id"]: row for row in report["cases"]}
        items = []
        for group in groups:
            orders, statuses = {}, {}
            for i, variant in enumerate(group["variants"]):
                axis = variant.get("axis", str(i))
                row = records[variant["id"]]
                orders[axis] = [variant["roles"].index(k) for k in row["candidate"]["order"]]
                statuses[axis] = row["status"]
            items.append(dict(slice=group["slice"], orders=orders, statuses=statuses,
                              met="fail" not in statuses.values()))
        result.append(items)
    return result
