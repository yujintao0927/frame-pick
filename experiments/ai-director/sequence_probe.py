"""Development-only precedence checks. Public inputs are measured without labels."""
import itertools
import json
from collections import Counter

import director
import sequence
import shuffle

# Local partial orders only. Adjacent letters in each pair refer to the keys below.
# Unconstrained pairs may appear in either order, but should not be swapped.
CASES = [
    ("topics", "按地点、时间、费用的顺序讲。",
     {"p": "地点在校内。", "t": "时间是周末。", "m": "费用自理。"}, "pt pm tm"),
    ("condition", "先讲有车，再讲没有车。",
     {"p": "有车可以走高速。", "n": "没有车可以坐船。"}, "pn"),
    ("branches", "", {"p": "如果已登记，可以进场。", "n": "否则，先登记。"}, "pn"),
    ("quote", "", {"q": "朋友说，写得越长越好。", "r": "我不赞成，篇幅要适当。"}, "qr"),
    ("qualification", "保留适用范围。",
     {"p": "我推荐先练短跑。", "s": "这条建议仅适用于有基础的学员。"}, "ps"),
    ("stepTies", "讲解流程。",
     {"m": "第一步，报名。", "a": "补充第一步，填好邮箱。", "b": "补充第一步，附上照片。",
      "n": "第二步，打印准考证。"}, "ma mb mn an bn"),
    ("fixNumber", "保留更正。", {"o": "合计是六封。", "f": "刚才数字说错了，实际是八封。"}, "of"),
    ("fixPlace", "", {"o": "集合在东街。", "f": "纠正一下，不是东街，而是西街。"}, "of"),
    ("reference", "", {"t": "我有一份资料目录。", "s": "前面提到的“资料目录”，请备份。"}, "ts"),
    ("barrier", "", {"q": "有人觉得，背题就够。", "r": "我不同意，要理解。", "x": "天气转凉了。"}, "qr"),
    ("multipleSources", "", {"q": "有人认为慢跑有益。", "r": "我不认同，需要证据。", "t": "老师说要早睡。"}, ""),
    ("contradiction", "先反驳，再引述。", {"q": "有人说，一周足够。", "r": "我不认同，还要更久。"}, ""),
    ("separate", "不同话题分别讲。", {"x": "否则，请电话联系。", "p": "如果下雨就带伞。"}, ""),
    ("unitMismatch", "", {"o": "总共是八名。", "f": "刚才数字说错了，实际是六组。"}, ""),
    ("ambiguousTopic", "先讲设备，再讲使用。",
     {"a": "设备的尺寸要合适。", "b": "设备要定期维护。", "c": "使用时请戴手套。"}, ""),
    ("unsupported", "先谈饭钱，再谈路费。", {"m": "午餐要自费。", "t": "公交刷卡就行。"}, "mt"),
]


def observe(audit, required=None):
    old, new = audit["before"], audit["plan"]["order"]
    unknown = {frozenset(u["pair"]) for u in audit["uncertain"]}
    flipped = {frozenset((a, b)) for a, b in itertools.combinations(old, 2) if new.index(a) > new.index(b)}
    counts = Counter(rows=1, changedRows=int(old != new), flips=len(flipped),
                     uncertainRows=int(bool(unknown)), uncertainPairs=len(unknown))
    counts.update(u["reason"] for u in audit["uncertain"])
    if required is None:
        return counts
    counts.update(dict(required=len(required), absent=0, beforeWrong=0, afterWrong=0, fixed=0,
                       introduced=0, unresolvedRequired=0,
                       unconstrainedFlips=len(flipped - {frozenset(p) for p in required})))
    for a, b in required:
        if a not in old or b not in old:
            counts["absent"] += 1
            continue
        before, after = old.index(a) > old.index(b), new.index(a) > new.index(b)
        counts["beforeWrong"] += before
        counts["afterWrong"] += after
        counts["fixed"] += before and not after
        counts["introduced"] += not before and after
        counts["unresolvedRequired"] += frozenset((a, b)) in unknown
    return counts


def check(data, brief, method):
    report = sequence.inspect_order(data, brief, method)
    plan = report["plan"]
    base = (sequence.polarity.decide(data, brief) if method == "polarity"
            else shuffle.decide(data, brief)[method])
    if (report["before"] != base["order"] or set(plan["order"]) != set(base["order"])
            or plan["review"] != base["review"] or plan["drop"] != base["drop"]):
        raise ValueError("selectionChanged")
    for item in report["uncertain"]:
        a, b = item["pair"]
        if plan["order"].index(a) > plan["order"].index(b):
            raise ValueError("unprovedSwap")
    return report


def experiment():
    public = director.read_inputs(director.INPUT)
    result = {}
    for base in sequence.BASES:
        totals = dict(synthetic=Counter(), originals=Counter(), variants=Counter(), cases={}, publicChanges=[])
        for name, brief, data, rules in CASES:
            counts = Counter()
            for seq in itertools.permutations(data):
                report = check({k: data[k] for k in seq}, brief, base)
                counts.update(observe(report, rules.split()))
            totals["cases"][name] = counts
            totals["synthetic"].update(counts)
        for key, (data, brief, _) in public.items():
            ids = tuple(data)
            for seq in itertools.chain([ids], shuffle.orders(ids)):
                report = check({k: data[k] for k in seq}, brief, base)
                counts = observe(report)
                totals["originals" if seq == ids else "variants"].update(counts)
                if counts["changedRows"]:
                    totals["publicChanges"].append(dict(id=key, input=seq, **report))
        result[base] = totals
    return result


if __name__ == "__main__":
    print(json.dumps(experiment()))
