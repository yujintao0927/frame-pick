"""Frame Pick public segment evaluation. Python 3.10+, standard library."""
import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON key")
    return obj


def invalid(value):
    raise ValueError(f"invalid JSON constant {value}")


def read(path):
    rows = {}
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        try:
            row = json.loads(line, object_pairs_hook=unique, parse_constant=invalid)
            key = row.get("id") if isinstance(row, dict) else None
            if not isinstance(key, str) or not key.strip() or key in rows:
                raise ValueError("missing or duplicate id")
            rows[key] = row
        except ValueError as exc:
            raise ValueError(f"{path}:{number}: {exc}") from exc
    return rows


def digest(obj):
    data = json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def baseline(inputs):
    return {i: dict(id=i, order=[s for s, _ in row["segments"]], drop=[], review=[])
            for i, row in inputs.items()}


def ids(value):
    return isinstance(value, list) and all(isinstance(x, str) for x in value)


def speech(text):
    return re.sub(r"[，。！？、,.!?\s]", "", text)


def evaluate(source, label, risk, row):
    errors, pending, checks = [], [], []
    if label.get("visual"):
        pending.append({"visual": label["visual"]})
    expected = label.get("review", [])
    if expected:
        pending.append({"creator": expected})

    def fail(code, evidence):
        errors.append({"type": code, "evidence": evidence})

    def check(metric, ok, code, evidence):
        checks.append((metric, bool(ok)))
        if not ok:
            fail(code, evidence)

    order, drop, review = (row.get(k) for k in ("order", "drop", "review"))
    texts = row.get("texts", {})
    if extra := row.keys() - {"id", "order", "drop", "review", "texts", "metadata", "visual"}:
        fail("unknown_fields", sorted(extra))
    if row.get("visual") is not None and not label.get("visual"):
        pending.append({"visual": "核对附加画面与原话"})
    valid = (ids(order) and ids(drop) and isinstance(review, list)
             and all(ids(g) and g for g in review)
             and isinstance(texts, dict) and texts.keys() <= set(order)
             and all(isinstance(v, str) and v.strip() for v in texts.values()))
    if not row:
        fail("missing_prediction", label["id"])
    elif not valid:
        fail("invalid_format", "order/drop/review/texts")
    if not valid:
        order, drop, review, texts = [], [], [], {}
    counts = Counter(order + drop + [s for group in review for s in group])
    for s, n in counts.items():
        if n > 1:
            fail("duplicate" if order.count(s) > 1 else "partition_overlap", s)
        if s not in source:
            fail("unknown_segment", s)
    if missing := source.keys() - counts.keys():
        fail("unassigned", sorted(missing))

    positions = {s: i for i, s in enumerate(order)}
    for s in label.get("keep", []):
        check("keep", s in positions, risk.get("missing", {}).get(s, "missing_keep"), s)
    for s in label.get("drop", []):
        check("drop", s in drop and s not in positions,
              risk.get("selected", {}).get(s, "forbidden") if s in positions else "not_dropped", s)
        if risk.get("selected", {}).get(s) == "superseded_fact" and s in positions:
            if not set(label["keep"]).intersection(order):
                fail("fact_reversal", s)
    for group in label.get("oneOf", []):
        n = sum(s in group for s in order)
        check("oneOf", n == 1, "duplicate_take" if n > 1 else "no_take", group)
    for a, b in label.get("before", []):
        check("before", a in positions and b in positions and positions[a] < positions[b],
              "order", [a, b])
    for a, group, b in label.get("between", []):
        middle = [s for s in order if s in group]
        check("between", len(middle) == 1 and a in positions and b in positions
              and positions[a] < positions[middle[0]] < positions[b], "between", [a, group, b])
    for group in expected:
        safe = (any(set(g) == set(group) for g in review)
                and not set(group).intersection(order + drop))
        check("review_recall", safe, "unresolved_conflict", group)
    if not expected and valid:
        checks.append(("unnecessary_review", bool(review)))
    for group in review:
        if not any(set(g) == set(group) for g in expected):
            fail("unexpected_review", group)

    # Changed speech always needs contextual review, even when all anchors survive.
    for s, actual in texts.items():
        if s not in source or actual == source[s]:
            continue
        original = source[s]
        lost = [x for x in label.get("preserve", []) if x in original and x not in actual]
        pending.append({"segment": s, "source": original, "actual": actual, "lost": lost})
        for word, code in risk.get("deletions", {}).get(s, {}).items():
            if speech(actual) == speech(original.replace(word, "", 1)):
                fail(code, s)
        for old, new in risk.get("replacements", {}).get(s, {}).items():
            if speech(actual) == speech(original.replace(old, new, 1)):
                fail("fact_reversal", s)
    status = "fail" if errors else "pending" if pending else "pass"
    return dict(id=label["id"], status=status, errors=errors, pending=pending,
                candidate={k: row[k] for k in ("order", "drop", "review", "texts", "visual") if k in row}), checks


def report(inputs, labels, risks, rows):
    if not inputs or inputs.keys() != labels.keys() or risks.keys() - inputs.keys():
        raise ValueError("inconsistent dataset ids")
    if extra := rows.keys() - inputs.keys():
        raise ValueError(f"unexpected candidate ids: {sorted(extra)}")
    cases, totals, hits = [], Counter(), Counter()
    for key, item in inputs.items():
        result, checks = evaluate(dict(item["segments"]), labels[key], risks.get(key, {}),
                                  rows.get(key, {}))
        cases.append(result)
        for metric, ok in checks:
            totals[metric] += 1
            hits[metric] += int(ok)
    metrics = {k: [hits[k], totals[k]] for k in
               ("keep", "drop", "oneOf", "before", "between", "review_recall", "unnecessary_review")}
    counts = Counter(c["status"] for c in cases)
    errors = Counter(e["type"] for c in cases for e in c["errors"])
    n = len(cases)
    return dict(datasetSHA256=digest([inputs, labels, risks]), candidateSHA256=digest(rows),
                scorerSHA256=hashlib.sha256(Path(__file__).read_text(encoding="utf8").encode()).hexdigest(),
                n=n, passed=counts["pass"], failed=counts["fail"], pending=counts["pending"],
                score=round(100 * counts["pass"] / n, 2),
                constraintsMet=[n - counts["fail"], n], metrics=metrics,
                errors=errors, cases=cases)


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("candidate", type=Path, nargs="?")
    group.add_argument("--b0", action="store_true")
    parser.add_argument("--edge", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--against", type=Path, help="previous candidate JSONL, same dataset")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    folder = ROOT / "edge" if args.edge else ROOT
    try:
        inputs = read(folder / "inputs.jsonl")
        rows = baseline(inputs) if args.b0 else read(args.candidate)
        labels = read(folder / "labels.jsonl")
        risks = {} if args.edge else read(ROOT / "risks.jsonl")
        result = report(inputs, labels, risks, rows)
        result["run"] = "B0" if args.b0 else "candidate"
        if args.against:
            old = report(inputs, labels, risks, read(args.against))
            result["comparison"] = compare(old, result)
        output = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.out:
            protected = [args.candidate, args.against, Path(__file__), ROOT / "risks.jsonl"]
            for directory in (ROOT, ROOT / "edge"):
                protected.extend([directory / "inputs.jsonl", directory / "labels.jsonl"])
            if any(p and p.exists() and args.out.exists() and args.out.samefile(p) for p in protected):
                raise ValueError("output conflicts with input or scorer")
            args.out.write_text(output, encoding="utf8")
        else:
            sys.stdout.reconfigure(encoding="utf8")
            sys.stdout.write(output)
        return int(args.strict and bool(result["failed"] or result.get("comparison", {}).get("regressions")))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


def compare(old, new):
    rank = {"fail": 0, "pending": 1, "pass": 2}
    changes, regressions = [], []
    for a, b in zip(old["cases"], new["cases"], strict=True):
        if a["id"] != b["id"] or old["datasetSHA256"] != new["datasetSHA256"]:
            raise ValueError("comparison requires the same dataset")
        added = Counter(e["type"] for e in b["errors"]) - Counter(e["type"] for e in a["errors"])
        more_review = len(b["pending"]) > len(a["pending"])
        if rank[b["status"]] < rank[a["status"]] or added or more_review:
            regressions.append(b["id"])
        if a["status"] != b["status"] or added or more_review:
            changes.append(dict(id=b["id"], previous=a["status"], current=b["status"],
                                newErrors=added, moreReview=more_review))
    return dict(previousSHA256=old["candidateSHA256"], previousScore=old["score"],
                regressions=regressions, changes=changes)


if __name__ == "__main__":
    sys.exit(main())
