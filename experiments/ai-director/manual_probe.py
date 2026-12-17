"""Development-only local manual review contrasts on self-made Chinese data.

Each case is run in original order, with renamed segment IDs and across every
non-original permutation of the same utterances. Only manual.py and frozen
sources are read; no evaluation label, private input, model or service is used.
"""
import hashlib
import itertools
import json
import random
from collections import Counter
from copy import deepcopy

import director
import manual
import review

SEED = 1729
RENAME_TRIALS = 4

CASES = [
    dict(name="retake-both-confirm", category="重录双选",
         brief="这两遍都保留原话，不替我选。",
         segments=[("ta", "第一步，写清你负责的模块。"),
                   ("tb", "第一步，把你负责的模块写清楚。"),
                   ("note", "补充第一步，说明团队分工。"),
                   ("tail", "第二步，检查一遍再提交。")],
         expectKinds={"retake": 1}),
    dict(name="retake-pending-review", category="重录待核",
         brief="核对两遍录音中的联系对象。",
         segments=[("family", "第一步，联系员工家属。"),
                   ("both", "第一步，联系员工、家属。"),
                   ("extra", "下期再见。")],
         expectKinds={"retake": 1}),
    dict(name="retake-complete-control", category="完整优先控制",
         brief="相同内容只选一遍，优先讲完整的。",
         segments=[("cut", "先看招聘信息……"),
                   ("full", "先看招聘信息里的地点。")],
         expectKinds={}),
    dict(name="order-step-ties", category="排序不确定",
         brief="讲解流程。",
         segments=[("m", "第一步，报名。"),
                   ("a", "补充第一步，填好邮箱。"),
                   ("b", "补充第一步，附上照片。"),
                   ("n", "第二步，打印准考证。")],
         expectKinds={"order": 1}),
    dict(name="order-cycle", category="排序不确定",
         brief="先反驳，再引述。",
         segments=[("q", "有人说，一周足够。"),
                   ("r", "我不认同，还要更久。")],
         expectKinds={"order": 1}),
    dict(name="order-unit-mismatch", category="排序不确定",
         brief="",
         segments=[("o", "总共是八名。"),
                   ("f", "刚才数字说错了，实际是六组。")],
         expectKinds={"order": 1}),
    dict(name="order-multiple-sources", category="排序不确定",
         brief="保留发言归属。",
         segments=[("q1", "朋友说，写得越长越好。"),
                   ("q2", "老师说，写得越长越好。"),
                   ("reply", "我不赞成，篇幅要适当。")],
         expectKinds={"order": 3}),
    dict(name="generic-review", category="局部待核复用",
         brief="两段都是同一轮真实投递的总数，没有口播稿。",
         segments=[("a", "我一共投了十份。"),
                   ("b", "我一共投了十五份。")],
         expectKinds={"review": 1}),
    dict(name="supplement-review", category="局部待核复用",
         brief="提醒大家如何修正填写错误。",
         segments=[("step", "第一步，先看岗位。"),
                   ("note", "补充第一步，重新来。")],
         expectKinds={"review": 1}),
]


def encode_row(name, brief, segments):
    line = json.dumps(dict(id=name, brief=brief, segments=segments),
                      ensure_ascii=False, separators=(",", ":"))
    return ({key: text for key, text in segments}, brief,
            hashlib.sha256(line.encode()).hexdigest())


def rows_for(cases):
    return {case["name"]: encode_row(case["name"], case["brief"], case["segments"])
            for case in cases}


def structure(state, back=None):
    back = back or {}
    plan = state["before"]
    mapped = {
        "order": [back.get(key, key) for key in plan["order"]],
        "drop": [back.get(key, key) for key in plan["drop"]],
        "review": [[back.get(key, key) for key in group] for group in plan["review"]],
    }
    cases = [(case["kind"], case["location"],
              [back.get(ref["segmentId"], ref["segmentId"]) for ref in case["refs"]])
             for case in state["cases"]]
    return dict(before=mapped, cases=cases)


def check_refs(rows, state, metrics):
    for source in state["sources"].values():
        if review.resolve_ref(rows, source["ref"]) != source["text"]:
            raise ValueError("staleReference")
        metrics["refLookups"] += 1
    for case in state["cases"]:
        for ref, text in zip(case["refs"], case["texts"]):
            if review.resolve_ref(rows, ref) != text:
                raise ValueError("staleCaseReference")
            source = state["sources"][ref["segmentId"]]
            if source["ref"] != ref or source["text"] != text:
                raise ValueError("mismatchedCaseReference")
            metrics["refLookups"] += 1


def outside_unchanged(before_order, after_order, members):
    return ([key for key in after_order if key not in members]
            == [key for key in before_order if key not in members])


def stale_checks(rows, key, state, case, base_answer, alternatives, metrics):
    checks = []
    bad = deepcopy(base_answer)
    bad["groupDigest"] = "stale"
    checks.append(("staleDigest", [bad]))
    bad = deepcopy(base_answer)
    bad["inputDigest"] = "stale"
    checks.append(("staleInput", [bad]))
    bad = deepcopy(base_answer)
    bad["method"] = state["method"] + ":other"
    checks.append(("staleMethod", [bad]))
    bad = deepcopy(base_answer)
    bad["confirmed"] = 1
    checks.append(("nonBoolConfirmed", [bad]))
    bad = deepcopy(base_answer)
    bad["simulated"] = False
    checks.append(("notSimulated", [bad]))
    bad = deepcopy(base_answer)
    bad["extra"] = True
    checks.append(("extraField", [bad]))
    bad = {name: value for name, value in base_answer.items() if name != "confirmed"}
    checks.append(("missingField", [bad]))
    defer = next(answer for answer in alternatives if answer["choice"] == "defer")
    bad = deepcopy(defer)
    bad["confirmed"] = True
    checks.append(("confirmedDefer", [bad]))
    bad = deepcopy(defer)
    bad["keepRefs"] = [case["refs"][0]]
    checks.append(("deferWithRefs", [bad]))
    bad = deepcopy(base_answer)
    bad["confirmed"] = False
    checks.append(("unconfirmedAction", [bad]))
    checks.append(("duplicateAnswer", [base_answer, base_answer]))
    if base_answer["keepRefs"]:
        ref = base_answer["keepRefs"][0]
        bad = deepcopy(base_answer)
        bad["keepRefs"] = [dict(ref, segmentDigest="0" * 64)] + base_answer["keepRefs"][1:]
        checks.append(("badRefDigest", [bad]))
        outside = next((name for name in state["sources"]
                        if name not in [r["segmentId"] for r in case["refs"]]), None)
        if outside is not None:
            bad = deepcopy(base_answer)
            bad["keepRefs"] = [state["sources"][outside]["ref"]] + base_answer["keepRefs"][1:]
            checks.append(("outsideRef", [bad]))
    if "select" not in case["allowed"]:
        bad = deepcopy(next(answer for answer in alternatives if answer["choice"] == "keepAll"))
        bad["choice"] = "select"
        checks.append(("invalidSelect", [bad]))
    if "reorder" not in case["allowed"]:
        bad = deepcopy(next(answer for answer in alternatives if answer["choice"] == "keepAll"))
        bad["choice"] = "reorder"
        checks.append(("invalidReorder", [bad]))
    if "reorder" in case["allowed"]:
        reorder = next(answer for answer in alternatives if answer["choice"] == "reorder")
        bad = deepcopy(reorder)
        bad["keepRefs"] = list(case["refs"])
        checks.append(("unchangedReorder", [bad]))
        bad = deepcopy(reorder)
        bad["keepRefs"] = [case["refs"][0]] + list(case["refs"][1:-1]) + [case["refs"][0]]
        checks.append(("duplicateReorder", [bad]))
        bad = deepcopy(reorder)
        bad["afterRef"] = case["refs"][0] if case["location"] == "order" else None
        checks.append(("badAnchor", [bad]))
    for other_base in manual.BASES:
        if other_base != state["base"]:
            other_state = manual.build_state(rows, key, other_base)
            checks.append(("otherBase:" + other_base, [base_answer], other_state))
            break
    segments, brief, _ = rows[key]
    ids = list(segments)
    changed = [
        ("textChanged", {**segments, ids[0]: segments[ids[0]] + "。"}, brief),
        ("briefChanged", segments, brief + "。"),
        ("orderChanged", {name: segments[name] for name in reversed(ids)}, brief),
    ]
    for label, seg, br in changed:
        changed_rows = {key: encode_row(key, br, [[name, seg[name]] for name in seg])}
        checks.append((label, [base_answer], manual.build_state(changed_rows, key)))
    for item in checks:
        target = item[2] if len(item) > 2 else state
        metrics["staleChecked"] += 1
        try:
            manual.apply(target, item[1])
        except ValueError:
            metrics["staleRejected"] += 1
            continue
        raise ValueError("staleAccepted:" + item[0])


def exercise_state(rows, key, metrics, expect_kinds=None, state=None):
    state = state or manual.build_state(rows, key)
    check_refs(rows, state, metrics)
    if expect_kinds is not None:
        if dict(Counter(case["kind"] for case in state["cases"])) != expect_kinds:
            raise ValueError("unexpectedCaseKinds:" + key)
    empty = manual.apply(state, [])
    if (empty["after"] != state["before"] or empty["changes"] or empty["orderChanges"]
            or empty["moot"]):
        raise ValueError("noAnswerChangedPlan")
    if empty["pending"] != [case["caseId"] for case in state["cases"]]:
        raise ValueError("pendingMismatch")
    expected_status = "needsReview" if state["cases"] else "replayed"
    if empty["status"] != expected_status:
        raise ValueError("emptyStatusMismatch")
    if state["cases"]:
        metrics["pendingRows"] += 1
    else:
        metrics["emptyCases"] += 1
    for case in state["cases"]:
        metrics["cases"] += 1
        metrics[case["kind"] + "Cases"] += 1
        alternatives = list(manual.alternatives(state, case))
        expected = Counter()
        for choice in ("keepAll", "reorder", "defer"):
            if choice in case["allowed"]:
                expected[choice] = 1
        if "select" in case["allowed"]:
            expected["select"] = len(case["refs"])
        if Counter(answer["choice"] for answer in alternatives) != expected:
            raise ValueError("alternativesMismatch")
        members = [ref["segmentId"] for ref in case["refs"]]
        for answer in alternatives:
            saved = deepcopy(answer)
            result = manual.apply(state, [answer])
            if answer != saved:
                raise ValueError("answerMutated")
            metrics["actionsChecked"] += 1
            metrics["choice:" + answer["choice"]] += 1
            director.validate(result["after"], state["sources"])
            if answer["choice"] == "defer":
                if (result["after"] != state["before"] or result["changes"]
                        or result["orderChanges"]):
                    raise ValueError("deferChangedPlan")
                if case["caseId"] not in result["pending"] or result["status"] != "needsReview":
                    raise ValueError("deferNotPending")
            else:
                if case["caseId"] in result["pending"]:
                    raise ValueError("confirmedStillPending")
                if answer["choice"] == "keepAll" and case["location"] == "order":
                    if result["after"] != state["before"]:
                        raise ValueError("keepAllChangedOrder")
                if answer["choice"] == "keepAll" and case["location"] == "review":
                    if [key for key in result["after"]["order"]
                            if key in state["before"]["order"]] != state["before"]["order"]:
                        raise ValueError("keepAllReorderedOutside")
                    if any(group == members for group in result["after"]["review"]):
                        raise ValueError("keepAllStillReview")
                if answer["choice"] in ("select", "reorder"):
                    if not outside_unchanged(state["before"]["order"],
                                             result["after"]["order"], set(members)):
                        metrics["outsideViolations"] += 1
                        raise ValueError("outsideOrderChanged")
                if answer["choice"] == "select":
                    kept = [ref["segmentId"] for ref in answer["keepRefs"]]
                    dropped = [name for name in members if name not in kept]
                    if any(name not in result["after"]["order"] for name in kept):
                        raise ValueError("selectedMissing")
                    if any(name in result["after"]["order"] for name in dropped):
                        raise ValueError("droppedStillOrder")
                    if any(name not in result["after"]["drop"] for name in dropped):
                        raise ValueError("droppedMissing")
                if answer["choice"] == "reorder":
                    actual = [name for name in result["after"]["order"] if name in members]
                    wanted = [ref["segmentId"] for ref in answer["keepRefs"]]
                    if actual != wanted:
                        raise ValueError("reorderMismatch")
                    if not result["orderChanges"] or result["orderChanges"][0]["after"] != wanted:
                        raise ValueError("orderChangeMissing")
        metrics["alternativesChecked"] += len(alternatives)
        checks = list(manual.alternatives(state, case))
        stale_checks(rows, key, state, case, next(a for a in checks if a["confirmed"]),
                     checks, metrics)
    if state["cases"]:
        batch = []
        for case in state["cases"]:
            choices = list(manual.alternatives(state, case))
            if case["kind"] == "retake":
                preferred = "reorder"
            elif case["kind"] == "review":
                preferred = "select" if "select" in case["allowed"] else "keepAll"
            else:
                preferred = "keepAll"
            batch.append(next(answer for answer in choices if answer["choice"] == preferred))
        result = manual.apply(state, batch)
        director.validate(result["after"], state["sources"])
        if result["status"] != "replayed" or result["pending"]:
            raise ValueError("batchNotResolved")
        metrics["batchResolved"] += 1
        metrics["batchMoot"] += len(result["moot"])
        deferred = deepcopy(batch)
        deferred[0] = next(answer for answer in manual.alternatives(state, state["cases"][0])
                           if answer["choice"] == "defer")
        result = manual.apply(state, deferred)
        if result["status"] != "needsReview" or state["cases"][0]["caseId"] not in result["pending"]:
            raise ValueError("deferBatchNotPending")
        metrics["deferBatchChecked"] += 1
    return state


def overlap_checks(rows, key, state, metrics):
    order_cases = [case for case in state["cases"] if case["kind"] == "order"]
    for index, first in enumerate(order_cases):
        for second in order_cases[index + 1:]:
            if not ({ref["segmentId"] for ref in first["refs"]}
                    & {ref["segmentId"] for ref in second["refs"]}):
                continue
            answers = [next(answer for answer in manual.alternatives(state, case)
                            if answer["choice"] == "reorder")
                       for case in (first, second)]
            metrics["overlapChecked"] += 1
            try:
                manual.apply(state, answers)
            except ValueError:
                metrics["overlapRejected"] += 1
            else:
                raise ValueError("overlapAccepted")
            return


def alias_map(ids, rng):
    aliases, used = {}, set()
    for key in ids:
        while True:
            alias = f"u{rng.getrandbits(96):024x}"
            if alias not in used:
                break
        used.add(alias)
        aliases[key] = alias
    return aliases


def variant_checks(rows, case, rng, metrics):
    state = manual.build_state(rows, case["name"])
    reference = structure(state)
    ids = [key for key, _ in case["segments"]]
    for _ in range(RENAME_TRIALS):
        alias = alias_map(ids, rng)
        back = {alias[key]: key for key in ids}
        segments = [[alias[key], text] for key, text in case["segments"]]
        renamed_rows = {case["name"]: encode_row(case["name"], case["brief"], segments)}
        renamed_state = manual.build_state(renamed_rows, case["name"])
        metrics["renamedStates"] += 1
        if structure(renamed_state, back) != reference:
            metrics["renameChanges"] += 1
            raise ValueError("renameChangedStructure:" + case["name"])
        exercise_state(renamed_rows, case["name"], metrics, state=renamed_state)
    for perm in itertools.permutations(ids):
        if list(perm) == ids:
            continue
        mapping = dict(case["segments"])
        segments = [[key, mapping[key]] for key in perm]
        variant_rows = {case["name"]: encode_row(case["name"], case["brief"], segments)}
        variant_state = manual.build_state(variant_rows, case["name"])
        metrics["orderVariants"] += 1
        exercise_state(variant_rows, case["name"], metrics, state=variant_state)


def experiment():
    metrics = Counter(
        cases=0, retakeCases=0, reviewCases=0, orderCases=0, pendingRows=0, emptyCases=0,
        alternativesChecked=0, actionsChecked=0, **{
            "choice:keepAll": 0, "choice:select": 0, "choice:reorder": 0, "choice:defer": 0},
        staleChecked=0, staleRejected=0, overlapChecked=0, overlapRejected=0,
        batchResolved=0, batchMoot=0, deferBatchChecked=0, refLookups=0,
        outsideViolations=0, renamedStates=0, renameChanges=0, orderVariants=0)
    rows = rows_for(CASES)
    rng = random.Random(SEED)
    records = []
    for case in CASES:
        state = exercise_state(rows, case["name"], metrics, case["expectKinds"])
        overlap_checks(rows, case["name"], state, metrics)
        variant_checks(rows, case, rng, metrics)
        records.append(dict(
            name=case["name"], category=case["category"], before=state["before"],
            cases=[dict(caseId=item["caseId"], kind=item["kind"], location=item["location"],
                        refs=item["refs"], texts=item["texts"])
                   for item in state["cases"]]))
    return dict(seed=SEED, renameTrials=RENAME_TRIALS, cases=records,
                totals=dict(metrics))


if __name__ == "__main__":
    manual.check_frozen()
    print(json.dumps(experiment(), ensure_ascii=False))
