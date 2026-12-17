"""Local B1 perturbations and a review-only alternative. No scoring or rendering."""
import argparse
import hashlib
import itertools
import json
import random
import re
from collections import Counter
from copy import deepcopy
from pathlib import Path

import director
import e01
from clips import B1_SHA256

EXTRA = Path(__file__).with_name("shuffle-inputs.jsonl")
SEED = 1729
NEG = re.compile(r"不|没|无|未曾|禁止|(?:^|[，。！？、你我后时请先也都]|千万)别")
AMOUNT = re.compile(r"([零〇一二两三四五六七八九十百千万亿\d]+)(份|人|次|家|元|天|个)")
METHODS = ("B1", "guarded")


def amount_key(text):
    """Compare only single quantities with matching units and textual context."""
    body = director.MARK.sub("", text).rstrip("，。！？…,.!? ")
    if len(AMOUNT.findall(body)) == 1:
        return AMOUNT.sub(r"#\2", body)
    return None


def number_pairs(data):
    """Use the surrounding claim, not a shared unit alone, to link two values."""
    for i, j in itertools.combinations(data, 2):
        a, b = data[i], data[j]
        shape = amount_key(a)
        if shape and shape == amount_key(b) and AMOUNT.findall(a) != AMOUNT.findall(b):
            yield "fact", i, j
        for old, new in ((i, j), (j, i)):
            fix = director.FIX.fullmatch(data[new])
            total = re.fullmatch(r"(?:一共|总共|合计)是(.+)", data[old])
            if fix and total and director.NUMBER.match(total[1]):
                before, after = (director.NUMBER.sub("#", s).rstrip("。！") for s in (total[1], fix[1]))
                if before == after:
                    yield "correction", old, new


def punctuation_risk(a, b):
    if a.rstrip("。") == b.rstrip("。"):
        return False
    return director.clean(a) == director.clean(b) or bool(re.search("[、？?！!…]", a+b))


def missing_context(first, later):
    """Only flag a response before a plausible quote or a shortened negative echo."""
    if re.match(r"^我不(?:同意|赞成|认同)", first) and re.match(r"^(有人说|有人认为|他们说)", later):
        return True
    echo = re.fullmatch(r"(?:真的|确实|再说一次)[，,](不[\u4e00-\u9fff]{1,4})[。！]?", first)
    return bool(echo and later.startswith("我" + echo[1]) and
                len(director.clean(later)) > len(echo[1]) + 1)


def guard(segments, brief, baseline, reasons):
    """Move ambiguous connected groups to review without choosing replacements."""
    flags = {}
    groups = [set(g) for g in baseline["review"]]

    def pause(code, *keys):
        flags.setdefault(code, []).append(list(keys))
        groups.append(set(keys))

    for key, text in segments.items():
        disowned = re.search(r"(这句说反了|这段作废)[。！]?$", text)
        sensitive = NEG.search(text) or "补充" in text or AMOUNT.search(text)
        if reasons.get(key) == "restart" and sensitive and not disowned:
            pause("sensitiveRestart", key)

    for i, j in itertools.combinations(baseline["order"], 2):
        if missing_context(segments[i], segments[j]):
            pause("context", i, j)

    for i, j in itertools.combinations(segments, 2):
        a, b = segments[i], segments[j]
        x, y = director.clean(a), director.clean(b)
        if punctuation_risk(a, b) and director.duplicate(a, b):
            pause("punctuation", i, j)
        short, long = (x, y) if len(x) <= len(y) else (y, x)
        if len(short) >= 4 and long.startswith(short) and NEG.search(long[len(short):]):
            pause("polarity", i, j)
    for kind, i, j in number_pairs(segments):
        if kind == "fact":
            pause("quantities", i, j)
        elif (reasons.get(i) != "corrected_by:" + j or "更正" not in brief
              or re.search("不同|分别|各自", brief)):
            pause("unclearCorrection", i, j)

    # A discarded take may depend on a take that itself became disputed.
    links = [set((key, why.split(":", 1)[1])) for key, why in reasons.items() if ":" in why]
    merged = []
    for group in groups:
        while True:
            size = len(group)
            for other in links + merged:
                if group & other:
                    group.update(other)
            if size == len(group):
                break
        merged = [old for old in merged if not old & group] + [group]
    held = set().union(*merged)
    result = {name: [k for k in baseline[name] if k not in held] for name in ("order", "drop")}
    result["review"] = [[k for k in segments if k in group] for group in merged]
    director.validate(result, segments)
    return result, flags


def orders(ids):
    """Exclude the reference. Exhaust short lists, then swaps and 64 reversal pairs."""
    if len(ids) <= 5:
        yield from itertools.islice(itertools.permutations(ids), 1, None)
        return
    seen = {ids}
    for i, j in itertools.combinations(range(len(ids)), 2):
        swap = list(ids)
        swap[i], swap[j] = swap[j], swap[i]
        seen.add(tuple(swap))
        yield tuple(swap)
    rng = random.Random(SEED)
    for _ in range(64):
        while True:
            seq = tuple(rng.sample(ids, len(ids)))
            if seq not in seen and seq[::-1] not in seen:
                break
        seen.update((seq, seq[::-1]))
        yield seq
        yield seq[::-1]


def statuses(plan):
    result = {key: name for name in ("order", "drop") for key in plan[name]}
    for group in plan["review"]:
        result.update(dict.fromkeys(group, frozenset(group)))
    return result


def change(data, before, after):
    """Count only a single same-slot, same-step paraphrase as a retake swap."""
    left, right = statuses(before), statuses(after)
    if left == right:
        return "same" if before["order"] == after["order"] else "orderOnly"
    diffs = [k for k in left if left[k] != right[k]]
    if len(diffs) == 2 and len(before["order"]) == len(after["order"]):
        a, b = (data[k] for k in diffs)
        if (all({left[k], right[k]} == {"order", "drop"} for k in diffs)
                and sum(i != j for i, j in zip(before["order"], after["order"])) == 1
                and director.duplicate(a, b) and not punctuation_risk(a, b)):
            return "retake"
    return "selection"


def observe(data, before, after):
    """Descriptive, overlapping text probes. No labels and no implicit pass/fail."""
    events = [change(data, before, after)]
    left, right = statuses(before), statuses(after)
    if after["review"]:
        events.append("pending")
    for name, keys in (
        ("supplement", [k for k, t in data.items() if t.startswith("补充")]),
        ("negative", [k for k, t in data.items() if NEG.search(t)]),
    ):
        if any(left[k] != right[k] for k in keys):
            events.append(name + "Changed")
        if any(right[k] == "drop" for k in keys):
            events.append(name + "Drop")
        if any(isinstance(right[k], frozenset) for k in keys):
            events.append(name + "Held")
    # Measure the two asserted sides separately from a truncated lead-in.
    pairs = list(number_pairs(data))
    for key, text in data.items():
        question, mark, answer = text.partition("？")
        if mark and NEG.search(answer):
            for other, claim in data.items():
                if claim.endswith("。") and claim[:-1] == question.removesuffix("吗"):
                    pairs.append(("polarity", key, other))
    for name, i, j in pairs:
        if left[i] != right[i] or left[j] != right[j]:
            events.append(name + "Changed")
        if {right[i], right[j]} == {"order", "drop"}:
            events.append(name + "One")
        if isinstance(right[i], frozenset) and right[i] == right[j]:
            events.append(name + "Held")
    return list(dict.fromkeys(events))


def decide(data, brief):
    base, reasons = director.rules(data, brief)
    director.validate(base, data)
    candidate, flags = guard(data, brief, base, reasons)
    return dict(input=list(data), B1=base, guarded=candidate, dropReasons=reasons, flags=flags)


def transport_controls():
    """Exercise the actual unchanged E01 resolver, varying one input at a time."""
    body = e01.example()
    original = e01.resolve(body)
    rng = random.Random(SEED)
    result = {}
    for axis in ("assetId", "arrival"):
        changes = 0
        for _ in range(64):
            request = deepcopy(body)
            if axis == "assetId":
                ids = {r["sourceId"]: f"db-{rng.getrandbits(96):024x}" for r in body["bindings"]}
                for row in request["bindings"] + request["imports"]:
                    row["assetId"] = ids[row["sourceId"]]
            else:
                rng.shuffle(request["imports"])
            actual = e01.resolve(request)
            mapping = {r["sourceId"]: r["assetId"] for r in request["bindings"]}
            expected = [dict(c, assetId=mapping[c["id"]]) for c in original["project"]["clips"]]
            changes += actual != dict(original, resolvedClips=expected)
        result[axis] = dict(trials=64, changes=changes)
    return result


def rename_control(data, brief, reference):
    rng = random.Random(SEED)
    changes = 0
    for _ in range(16):
        aliases = {f"id-{rng.getrandbits(96):024x}": key for key in data}
        actual = decide({alias: data[k] for alias, k in aliases.items()}, brief)
        for method in METHODS:
            p = actual[method]
            mapped = {field: [aliases[k] for k in p[field]] for field in ("order", "drop")}
            mapped["review"] = [[aliases[k] for k in g] for g in p["review"]]
            if mapped != reference[method]:
                changes += 1
                break
    return changes


def experiment():
    if hashlib.sha256(Path(director.__file__).read_bytes()).hexdigest() != B1_SHA256:
        raise ValueError("directorMismatch")
    controls = transport_controls()
    controls["segmentId"] = dict(trials=0, changes=0)
    cases, totals = [], {}
    for source, path in (("public", director.INPUT), ("synthetic", EXTRA)):
        totals[source] = dict(originals=0, variants=0, B1=Counter(), guarded=Counter())
        for key, (data, brief, digest) in director.read_inputs(path).items():
            reference = decide(data, brief)
            controls["segmentId"]["trials"] += 16
            controls["segmentId"]["changes"] += rename_control(data, brief, reference)
            runs = [reference]
            for seq in orders(tuple(data)):
                runs.append(decide({k: data[k] for k in seq}, brief))
            totals[source]["originals"] += 1
            totals[source]["variants"] += len(runs)-1
            counts = {}
            for method in METHODS:
                total = Counter()
                for run in runs:
                    events = observe(data, reference[method], run[method])
                    run[method + "Events"] = events
                    if run is not reference:
                        total.update(events)
                counts[method] = dict(total)
                totals[source][method].update(total)
            cases.append(dict(source=source, id=key, inputDigest=digest, variants=len(runs)-1,
                              counts=counts, runs=runs))
    return dict(seed=SEED, directorSha256=B1_SHA256, controls=controls, totals=totals, cases=cases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="new JSON file for all orders and both plans")
    args = parser.parse_args()
    report = experiment()
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
    print("controls", report["controls"])
    for case in report["cases"]:
        print(case["id"], case["variants"], case["counts"])
    print("totals", json.dumps(report["totals"]))
    return int(any(c["changes"] for c in report["controls"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
