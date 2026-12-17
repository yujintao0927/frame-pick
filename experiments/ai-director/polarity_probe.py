"""Local development checks only. No evaluation data or scorer imports."""
import json
from itertools import chain

import director
import polarity
import shuffle

# Each row contains a statement, an opposing take and a compatible alternative.
# The last two cases intentionally go beyond literal predicate substitution.
PAIRS = [
    ("subject", "甲区允许临时停车。", "甲区不允许临时停车。", "乙区不允许临时停车。"),
    ("time", "春季开放夜场。", "春季不开放夜场。", "冬季不开放夜场。"),
    ("object", "社团接受校外投稿。", "社团不接受校外投稿。", "社团不接受匿名投稿。"),
    ("condition", "交费后，可以转班。", "交费后，不能转班。", "交费前，不能转班。"),
    ("attribution", "决赛允许查阅讲义。", "决赛禁止查阅讲义。", "有人说决赛禁止查阅讲义。"),
    ("question", "晚班需要登记。", "晚班无需登记。", "晚班无需登记吗？"),
    ("uncertainty", "本周有空位。", "本周没有空位。", "本周可能没有空位。"),
    ("actor", "组长收到了邮件。", "组长没有收到邮件。", "组员没有收到邮件。"),
    ("outcome", "选手通过了海选。", "选手未通过海选。", "选手未通过复赛。"),
    ("same", "新版本支持离线保存。", "新版本不支持离线保存。", "新版本支持离线保存！"),
    ("paraphrase", "园内允许带食物。", "园内禁止带食品。", "园内禁止带宠物。"),
    ("differentVerb", "这次选拔我入围了。", "这次选拔我落选了。", "上次选拔我落选了。"),
]
CONTEXTS = [
    ("speaker", "我拿到了通知。", "我没拿到通知。", "同一人的两次口述。", "两位申请人讲述各自结果。"),
    ("implicitPlace", "七月允许带伞。", "七月不允许带伞。", "同一场馆的规定。", "对比两地当月的规定。"),
]
METHODS = (*shuffle.METHODS, "polarity")


def cases():
    for name, first, opposite, control in PAIRS:
        yield name, "conflict", first, opposite, "核对口播。"
        yield name, "control", first, control, "核对口播。"
    for name, first, second, same, separate in CONTEXTS:
        yield name, "conflict", first, second, same
        yield name, "control", first, second, separate


def measure(observations):
    counts = dict(conflict=0, control=0, miss=0, falseAlarm=0, pending=0)
    for kind, groups in observations:
        counts[kind] += 1
        counts["pending"] += bool(groups)
        if kind == "conflict":
            counts["miss"] += not any({"x", "y"} <= set(g) for g in groups)
        else:
            counts["falseAlarm"] += any({"x", "y"}.intersection(g) for g in groups)
    return counts


def compare(data, brief):
    frozen = shuffle.decide(data, brief)
    plans = {name: frozen[name] for name in shuffle.METHODS}
    plans["polarity"] = polarity.decide(data, brief)
    for plan in plans.values():
        director.validate(plan, data)
    return plans


def order_delta(before, after):
    common = set(before) & set(after)
    left = [key for key in before if key in common]
    right = [key for key in after if key in common]
    return dict(listChanged=before != after, comparable=len(common) >= 2, reordered=left != right)


def order_counts():
    return {name: dict(listChanged=0, comparable=0, reordered=0) for name in shuffle.METHODS}


def count_order(counts, plans):
    for method, totals in counts.items():
        for key, value in order_delta(plans[method]["order"], plans["polarity"]["order"]).items():
            totals[key] += value


def compare_pairs():
    observations = {name: [] for name in METHODS}
    order = order_counts()
    runs = []
    for name, kind, first, second, brief in cases():
        for reverse in (False, True):
            data = {"x": first, "extra": "请留存凭据。", "y": second}
            if reverse:
                data = dict(reversed(data.items()))
            plans = compare(data, brief)
            count_order(order, plans)
            for method, plan in plans.items():
                observations[method].append((kind, plan["review"]))
                if "extra" not in plan["order"]:
                    raise ValueError("unrelatedSegmentLost")
            runs.append(dict(name=name, kind=kind, reverse=reverse, segments=list(data.items()),
                             brief=brief, plans=plans))
    return dict(counts={key: measure(values) for key, values in observations.items()},
                orderVs=order, runs=runs)


def compare_public():
    counts = {name: dict(rows=0, changedVsGuarded=0, pending=dict.fromkeys(METHODS, 0), orderVs=order_counts())
              for name in ("originals", "variants")}
    for data, brief, _ in director.read_inputs(director.INPUT).values():
        ids = tuple(data)
        for seq in chain([ids], shuffle.orders(ids)):
            summary = counts["originals" if seq == ids else "variants"]
            plans = compare({key: data[key] for key in seq}, brief)
            count_order(summary["orderVs"], plans)
            summary["rows"] += 1
            summary["changedVsGuarded"] += plans["polarity"] != plans["guarded"]
            for method, plan in plans.items():
                summary["pending"][method] += bool(plan["review"])
    return counts


if __name__ == "__main__":
    print(json.dumps(dict(pairs=compare_pairs(), public=compare_public()), ensure_ascii=True))
