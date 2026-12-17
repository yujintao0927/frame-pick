"""Exhaust two tiny synthetic order-only cases. No labels, media or project writes."""
import json
import sys
from collections import Counter
from copy import deepcopy
from itertools import combinations, permutations, product

import manual
from manual_probe import encode_row


MIDDLES = {
    "filter": [("wet", "补充第一步，润湿滤纸。"),
               ("fold", "补充第一步，折好滤纸。"),
               ("place", "补充第一步，放入滤杯。")],
    "cap": [("take1", "补充第一步，记得盖紧瓶盖。"),
            ("take2", "补充第一步，别忘了把盖子拧好。")],
}


def fixture(key):
    segments = [("start", "第一步，准备好器具。"), *MIDDLES[key], ("end", "第二步，记录结果。")]
    return manual.build_state({key: encode_row(key, "核对演示的补充说明。", segments)}, key)


def members(state):
    # Restrict this demonstration to a block with every pair explicitly uncertain.
    block = state["before"]["order"][1:-1]
    pairs = [tuple(r["segmentId"] for r in c["refs"]) for c in state["cases"]]
    if (len(block) not in (2, 3) or sorted(pairs) != sorted(combinations(block, 2))
            or any(c["kind"] != "order" for c in state["cases"])):
        raise ValueError("unsupportedBlock")
    return block


def propose(state, kind, requested):
    """Record a human request separately; never send it to manual as an answer."""
    block = members(state)
    sources = [state["sources"][key] for key in block]
    refs = [source["ref"] for source in sources]
    proposal = dict(kind=kind, sources=sources, current=manual.apply(state, []))
    if kind == "groupOrder" and len(block) == 3:
        if len(requested) != len(refs) or any(ref not in requested for ref in refs):
            raise ValueError("expectedFullPermutation")
        order = list(state["before"]["order"])
        order[1:-1] = [ref["segmentId"] for ref in requested]
        proposal["suggestedOrder"] = order
    elif kind == "compareTakes" and len(block) == 2:
        if len(requested) != 1 or requested[0] not in refs:
            raise ValueError("expectedOnePreference")
        proposal["preferredRef"] = requested[0]
    else:
        raise ValueError("unsupportedRequest")
    return deepcopy(proposal)


def enumerate_batches(state):
    block = members(state)
    options = [[None, *manual.alternatives(state, c)] for c in state["cases"]]
    counts, full = Counter(), Counter()
    witnesses = {}
    for batch in product(*options):
        answers = [a for a in batch if a is not None]
        try:
            result = manual.apply(state, answers)
        except ValueError as exc:
            outcome = str(exc)
            if outcome not in ("overlappingLocalCases", "conflictingLocalOrder"):
                raise
        else:
            outcome = result["status"]
            order = result["after"]["order"]
            if (order[0] != "start" or order[-1] != "end" or result["after"]["drop"]
                    or result["after"]["review"] or sorted(order[1:-1]) != sorted(block)):
                raise AssertionError("unexpected change outside the order operation")
            witness = dict(choices=[a["choice"] if a else None for a in batch],
                           pending=result["pending"])
            witnesses.setdefault(tuple(order[1:-1]), {}).setdefault(outcome, witness)
        counts[outcome] += 1
        if len(answers) == len(batch):
            full[outcome] += 1

    goals = list(permutations(block))
    if len(block) == 2:
        goals.extend((key,) for key in block)
    targets = []
    for goal in goals:
        found = witnesses.get(goal, {})
        reach = "complete" if "replayed" in found else "previewOnly" if found else "unreachable"
        targets.append(dict(order=list(goal), reach=reach,
                            witness=found.get("replayed", found.get("needsReview"))))
    return dict(caseIds=[c["caseId"] for c in state["cases"]], batches=sum(counts.values()),
                outcomes=dict(counts), fullyAnswered=dict(full), targets=targets)


def experiment():
    manual.check_frozen()
    reports = {}
    # Scripted human requests, independent of the enumeration and its outcomes.
    for key, kind, ids in (("filter", "groupOrder", ["fold", "place", "wet"]),
                           ("cap", "compareTakes", ["take2"])):
        state = fixture(key)
        refs = [state["sources"][name]["ref"] for name in ids]
        reports[key] = dict(**enumerate_batches(state), proposal=propose(state, kind, refs))
    return reports


if __name__ == "__main__":
    sys.stdout.buffer.write((json.dumps(experiment(), ensure_ascii=False, indent=2) + "\n").encode())
