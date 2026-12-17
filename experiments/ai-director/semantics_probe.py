"""Development-only semantic contrasts.

Only self-made Chinese synthetic utterances are used here. Each case is run
three ways: original order, rename-only (same order/content) and order-only
(every non-original permutation, same IDs/content). Raw outcomes are recorded
without reading any evaluation label or private sample.
"""
import hashlib
import itertools
import json
import random
from collections import Counter, defaultdict

import director
import replay
import review
import semantics
import sequence

SEED = 1729
RENAME_TRIALS = 16

CASES = [
    dict(name="retake-keep-both", category="等价重录",
         brief="这两遍都保留原话，不替我选。",
         segments=[("ta", "第一步，写清你负责的模块。"),
                   ("tb", "第一步，把你负责的模块写清楚。"),
                   ("note", "补充第一步，说明团队分工。"),
                   ("tail", "最后，检查一遍再提交。")],
         pair=("ta", "tb"), mustKeep=["ta", "tb", "note", "tail"],
         expectedReview=[], unrelated=["note", "tail"], disputed=True),
    dict(name="retake-punctuation", category="等价重录",
         brief="核对两遍录音中的联系对象。",
         segments=[("family", "第一步，联系员工家属。"),
                   ("both", "第一步，联系员工、家属。"),
                   ("extra", "下期再见。")],
         pair=("family", "both"), mustKeep=["family", "both", "extra"],
         expectedReview=["family", "both"], unrelated=["extra"], disputed=True),
    dict(name="retake-complete", category="等价重录",
         brief="相同内容只选一遍，优先讲完整的。",
         segments=[("cut", "先看招聘信息……"),
                   ("full", "先看招聘信息里的地点。"),
                   ("intro", "今天聊聊求职。")],
         pair=("cut", "full"), mustKeep=["full", "intro"],
         expectedReview=[], unrelated=["intro"], disputed=False),
    dict(name="emphasis-echo", category="强调",
         brief="保留强调。",
         segments=[("echo", "真的，不建议。"),
                   ("main", "我不建议加班到很晚。"),
                   ("tail", "第二点，先保证睡眠。")],
         pair=("main", "echo"), mustKeep=["main", "echo", "tail"],
         expectedReview=[], unrelated=["tail"], disputed=True),
    dict(name="emphasis-repeat", category="强调",
         brief="保留强调，按原顺序。",
         segments=[("first", "第一步，确定自己的目标。"),
                   ("again", "第一步，确定自己的目标。"),
                   ("after", "最后，坚持复盘。")],
         pair=("first", "again"), mustKeep=["first", "again", "after"],
         expectedReview=[], unrelated=["after"], disputed=True),
    dict(name="question-direct", category="疑问与断言",
         brief="保留问答。",
         segments=[("q", "需要带证件吗？"),
                   ("a", "需要带证件。"),
                   ("tail", "看完再决定。")],
         pair=("q", "a"), mustKeep=["q", "a", "tail"],
         expectedReview=[], unrelated=["tail"], disputed=True),
    dict(name="question-negated", category="疑问与断言",
         brief="保留问答。",
         segments=[("q", "图书馆可以带包吗？"),
                   ("a", "图书馆不可以带包。"),
                   ("tail", "看完再决定。")],
         pair=("q", "a"), mustKeep=["q", "a", "tail"],
         expectedReview=[], unrelated=["tail"], disputed=True),
    dict(name="quote-unique", category="引述反驳",
         brief="保留适用条件及发言归属。",
         segments=[("quote", "有人说，简历一定要一页。"),
                   ("reply", "我不同意，这要看岗位要求。"),
                   ("tail", "后面还会补充。")],
         pair=("quote", "reply"), mustKeep=["quote", "reply", "tail"],
         expectedReview=[], unrelated=["tail"], disputed=True),
    dict(name="quote-sources", category="引述反驳",
         brief="保留发言归属。",
         segments=[("q1", "朋友说，写得越长越好。"),
                   ("q2", "老师说，写得越长越好。"),
                   ("reply", "我不赞成，篇幅要适当。"),
                   ("tail", "下期再见。")],
         pair=("q1", "reply"), mustKeep=["q1", "q2", "reply", "tail"],
         expectedReview=[], unrelated=["tail"], disputed=True),
    dict(name="conditional-branches", category="条件否定",
         brief="先讲已登记，再讲没有登记。",
         segments=[("yes", "如果已登记，就可以进场。"),
                   ("no", "如果没有登记，就要先去前台。"),
                   ("tail", "记得带好证件。")],
         pair=("yes", "no"), mustKeep=["yes", "no", "tail"],
         expectedReview=[], unrelated=["tail"], disputed=True),
    dict(name="conditional-otherwise", category="条件否定",
         brief="保留适用条件。",
         segments=[("cond", "如果已经领票，请直接进场。"),
                   ("else", "否则，请先到前台领票。"),
                   ("tail", "有问题请问工作人员。")],
         pair=("cond", "else"), mustKeep=["cond", "else", "tail"],
         expectedReview=[], unrelated=["tail"], disputed=True),
    dict(name="supplement-false-restart", category="新增补录",
         brief="提醒大家如何修正填写错误。",
         segments=[("step", "第一步，先看岗位。"),
                   ("note", "补充第一步，填错后别点重新来。"),
                   ("tail", "后面还有第二步。")],
         pair=("step", "note"), mustKeep=["step", "note", "tail"],
         expectedReview=[], unrelated=["tail"], disputed=True),
    dict(name="supplement-ambiguous", category="新增补录",
         brief="提醒大家如何修正填写错误。",
         segments=[("step", "第一步，先看岗位。"),
                   ("note", "补充第一步，重新来。")],
         pair=("step", "note"), mustKeep=["step"],
         expectedReview=["note"], unrelated=[], disputed=False),
    dict(name="supplement-generic", category="新增补录",
         brief="先讲步骤，再讲补充。",
         segments=[("step", "第一步，看岗位。"),
                   ("note", "还有一点，投递前核对邮箱。"),
                   ("tail", "下期再见。")],
         pair=("step", "note"), mustKeep=["step", "note", "tail"],
         expectedReview=[], unrelated=["tail"], disputed=True),
]


def synthetic_rows():
    rows = {}
    for case in CASES:
        encoded = json.dumps(dict(id=case["name"], brief=case["brief"],
                                  segments=case["segments"]), ensure_ascii=False,
                             separators=(",", ":")).encode()
        rows[case["name"]] = (dict(case["segments"]), case["brief"],
                              hashlib.sha256(encoded).hexdigest())
    return rows


def baseline_decide(segments, brief):
    return sequence.decide(segments, brief, "polarity")


def measures(case, plan, input_order):
    order, drop = set(plan["order"]), set(plan["drop"])
    review_keys = {key for group in plan["review"] for key in group}
    pair = case.get("pair")
    disputed = case.get("disputed", False)
    unrelated = case.get("unrelated", [])
    kept_unrelated = [key for key in plan["order"] if key in unrelated]
    expected_unrelated = [key for key in input_order if key in unrelated and key in order]
    side = (bool(pair and disputed)
            and ((pair[0] in order and pair[1] in drop)
                 or (pair[1] in order and pair[0] in drop)))
    return dict(
        runs=1,
        bothSelected=int(bool(pair and pair[0] in order and pair[1] in order)),
        mustKeepDropped=sum(key in drop for key in case["mustKeep"]),
        extraReview=len(review_keys - set(case.get("expectedReview", []))),
        sideTaken=int(side),
        remainingFlips=int(kept_unrelated != expected_unrelated),
        unrelatedLost=sum(key not in order for key in unrelated),
        pendingSegments=len(review_keys),
        pendingRows=int(bool(review_keys)),
        kept=len(plan["order"]),
        dropped=len(plan["drop"]),
        remainingOrder=kept_unrelated,
    )


def add_counts(total, item):
    for key, value in item.items():
        if key == "remainingOrder":
            continue
        total[key] += value


def remap_plan(plan, alias_to_key):
    return dict(
        order=[alias_to_key[key] for key in plan["order"]],
        drop=[alias_to_key[key] for key in plan["drop"]],
        review=[[alias_to_key[key] for key in group] for group in plan["review"]],
    )


def replay_state(case, plan, digest):
    sources = {key: dict(text=text, ref=review.source_ref(case["name"], digest, key, text))
               for key, text in case["segments"]}
    groups = []
    for group in plan["review"]:
        refs = [sources[key]["ref"] for key in group]
        identity = json.dumps(["semantics", plan, refs], sort_keys=True, separators=(",", ":"))
        groups.append(dict(groupDigest=hashlib.sha256(identity.encode()).hexdigest(), refs=refs))
    return dict(simulated=True, id=case["name"], method="semantics",
                inputDigest=digest, brief=case["brief"], sources=sources,
                before=plan, groups=groups)


def replay_checks(rows, case, plan):
    """Exercise review source lookup and replay alternatives for local groups."""
    digest = rows[case["name"]][2]
    state = replay_state(case, plan, digest)
    checked = len(state["groups"])
    for group in state["groups"]:
        for ref in group["refs"]:
            if review.resolve_ref(rows, ref) != state["sources"][ref["segmentId"]]["text"]:
                raise ValueError("staleReference")
        answers = list(replay.alternatives(state, group))
        if not answers:
            raise ValueError("missingAlternatives")
        if replay.apply(state, [])["status"] != "needsReview":
            raise ValueError("unansweredGroupNotPending")
        for answer in answers:
            result = replay.apply(state, [answer])
            director.validate(result["after"], state["sources"])
            if not answer["confirmed"] and result["after"]["order"] != plan["order"]:
                raise ValueError("deferralChangedOrder")
    return checked


def alias_map(ids, rng):
    aliases = {}
    used = set()
    for key in ids:
        while True:
            alias = f"u{rng.getrandbits(96):024x}"
            if alias not in used:
                break
        used.add(alias)
        aliases[key] = alias
    return aliases


def new_group():
    return dict(runs=0, renameChanges=0, renamedBaselineChanges=0,
                semantics=Counter(), baseline=Counter(), replayGroups=0)


def experiment():
    rows = synthetic_rows()
    rng = random.Random(SEED)
    groups = {name: new_group() for name in ("original", "renamed", "reordered")}
    category_groups = defaultdict(lambda: {
        name: {method: Counter() for method in ("semantics", "baseline")}
        for name in ("original", "renamed", "reordered")})
    cases = []

    def observe_case_counts(case, group_name, sem_m, base_m):
        add_counts(groups[group_name]["semantics"], sem_m)
        add_counts(groups[group_name]["baseline"], base_m)
        add_counts(category_groups[case["category"]][group_name]["semantics"], sem_m)
        add_counts(category_groups[case["category"]][group_name]["baseline"], base_m)

    for case in CASES:
        case_segments = dict(case["segments"])
        ids = [key for key, _ in case["segments"]]
        original_order = list(ids)
        sem_plan = semantics.decide(case_segments, case["brief"])
        base_plan = baseline_decide(case_segments, case["brief"])
        sem_m = measures(case, sem_plan, original_order)
        base_m = measures(case, base_plan, original_order)
        observe_case_counts(case, "original", sem_m, base_m)
        groups["original"]["runs"] += 1
        replay_groups = replay_checks(rows, case, sem_plan)
        groups["original"]["replayGroups"] += replay_groups
        record = dict(
            name=case["name"], category=case["category"], brief=case["brief"],
            originalOrder=original_order,
            original=dict(plan=sem_plan, baseline=base_plan,
                          measures=sem_m, baselineMeasures=base_m,
                          replayGroups=replay_groups),
        )

        # Rename-only: same order and content, fresh unrelated IDs each trial.
        for trial in range(RENAME_TRIALS):
            alias = alias_map(ids, rng)
            alias_to_key = {alias[key]: key for key in ids}
            renamed = {alias[key]: case_segments[key] for key in ids}
            renamed_plan = semantics.decide(renamed, case["brief"])
            renamed_base = baseline_decide(renamed, case["brief"])
            groups["renamed"]["runs"] += 1
            mapped = remap_plan(renamed_plan, alias_to_key)
            if mapped != sem_plan:
                groups["renamed"]["renameChanges"] += 1
            mapped_base = remap_plan(renamed_base, alias_to_key)
            if mapped_base != base_plan:
                groups["renamed"]["renamedBaselineChanges"] += 1
            observe_case_counts(case, "renamed",
                                measures(case, mapped, original_order),
                                measures(case, mapped_base, original_order))
            if trial == 0:
                groups["renamed"]["replayGroups"] += replay_checks(rows, case, mapped)

        # Order-only: all non-original permutations of the same IDs and texts.
        reordered_count = 0
        for perm in itertools.permutations(ids):
            if list(perm) == ids:
                continue
            seg = {key: case_segments[key] for key in perm}
            sem = semantics.decide(seg, case["brief"])
            base = baseline_decide(seg, case["brief"])
            observe_case_counts(case, "reordered",
                                measures(case, sem, perm),
                                measures(case, base, perm))
            groups["reordered"]["runs"] += 1
            groups["reordered"]["replayGroups"] += replay_checks(rows, case, sem)
            reordered_count += 1
        record["orderVariants"] = reordered_count
        cases.append(record)

    for group in groups.values():
        for name in ("semantics", "baseline"):
            group[name] = dict(group[name])
    by_category = {
        category: {
            group: {method: dict(counts) for method, counts in methods.items()}
            for group, methods in category_groups[category].items()
        }
        for category in category_groups
    }
    return dict(seed=SEED, cases=cases, groups=groups, byCategory=by_category)


def main():
    report = experiment()
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
