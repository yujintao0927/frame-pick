"""Local manual review for retake pairs and uncertain ordering on the frozen 44b3e2d plan.

The frozen B1/guarded/polarity/sequence/semantics/review/replay modules are never
modified. Review items carry review.source_ref references that can be resolved
back to the original utterance with review.resolve_ref. Answers reuse replay's
whole-utterance answer shape and keepAll/select/defer checks, and add an explicit
reorder choice for retake pairs and uncertain order pairs. Segments outside a
reviewed local item keep their relative order.
"""
import argparse
import copy
import hashlib
import json
import sys
from pathlib import Path

import director
import polarity
import replay
import review
import semantics
import sequence
import shuffle
from clips import B1_SHA256, load_json

SHUFFLE_SHA256 = replay.SHUFFLE_SHA256
POLARITY_SHA256 = sequence.POLARITY_SHA256
SEQUENCE_SHA256 = semantics.SEQUENCE_SHA256
REVIEW_SHA256 = semantics.REVIEW_SHA256
REPLAY_SHA256 = "18d3acef714688963df93da7c2edb694826ed2fe221486e21f1764e75286a0d5"
SEMANTICS_SHA256 = "5ff7d6ee749cc9295aa0a14ad357b5107f315fdee69322b94f07b086f90b9c90"
BASES = semantics.BASES
ANSWER_FIELDS = {"simulated", "method", "inputDigest", "groupDigest", "confirmed",
                 "choice", "keepRefs", "afterRef"}


def check_frozen():
    for module, expected in (
        (director, B1_SHA256),
        (shuffle, SHUFFLE_SHA256),
        (polarity, POLARITY_SHA256),
        (sequence, SEQUENCE_SHA256),
        (review, REVIEW_SHA256),
        (replay, REPLAY_SHA256),
        (semantics, SEMANTICS_SHA256),
    ):
        if hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest() != expected:
            raise ValueError("baselineMismatch")


def case_digest(method, brief, before, kind, location, refs):
    identity = json.dumps(["manual", method, brief, before, kind, location, refs],
                          ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(identity.encode()).hexdigest()


def _similar_pair(a, b, reasons):
    return reasons.get(a) == "similar_to:" + b or reasons.get(b) == "similar_to:" + a


def build_state(rows, case_id, base="polarity"):
    if base not in BASES:
        raise ValueError("unknownBase")
    if case_id not in rows:
        raise ValueError("unknownInput")
    segments, brief, digest = rows[case_id]
    audit = semantics.inspect_order(segments, brief, base)
    plan = copy.deepcopy(audit["plan"])
    reasons = shuffle.decide(segments, brief)["dropReasons"]
    method = "semantics:" + base
    sources = {key: dict(text=text, ref=review.source_ref(case_id, digest, key, text))
               for key, text in segments.items()}
    cases, seen = [], set()

    def add_case(kind, location, members, reason, allowed):
        refs = [sources[key]["ref"] for key in members]
        cases.append(dict(
            caseId=f"{kind}:{'+'.join(members)}", kind=kind, location=location,
            refs=refs, texts=[segments[key] for key in members], reason=reason,
            allowed=allowed,
            groupDigest=case_digest(method, brief, plan, kind, location, refs)))
        seen.add(frozenset(members))

    for group in plan["review"]:
        if len(group) == 2 and _similar_pair(group[0], group[1], reasons):
            add_case("retake", "review", group,
                     "两遍重录都留在局部待核，请核对原话后决定保留两句、选一遍、调整先后或暂不处理。",
                     ["keepAll", "select", "reorder", "defer"])
        else:
            allowed = ["keepAll"] + (["select"] if len(group) >= 2 else []) + ["defer"]
            add_case("review", "review", group,
                     "证据不足的局部待核组，请核对原话后决定整组保留、选一段或暂不处理。",
                     allowed)

    for key in audit["released"]:
        reason = reasons.get(key, "")
        if not reason.startswith("similar_to:"):
            continue
        peer = reason.partition(":")[2]
        if peer not in plan["order"] or key not in plan["order"] or peer == key:
            continue
        members = [part for part in plan["order"] if part in (peer, key)]
        if frozenset(members) in seen:
            continue
        add_case("retake", "order", members,
                 "基线把后一遍重录当作等价重复丢弃，本次要求恢复为双选；请核对原话后决定保留两句、选一遍、调整先后或暂不处理。",
                 ["keepAll", "select", "reorder", "defer"])

    for item in audit["uncertain"]:
        a, b = item["pair"]
        if a not in plan["order"] or b not in plan["order"]:
            continue
        if frozenset((a, b)) in seen:
            continue
        members = [part for part in plan["order"] if part in (a, b)]
        add_case("order", "order", members,
                 f"先后关系未判定（{item['reason']}）：请核对原话后决定维持当前顺序、调整先后或暂不处理。",
                 ["keepAll", "reorder", "defer"])

    return dict(
        simulated=True, id=case_id, method=method, base=base,
        inputDigest=digest, brief=brief, before=plan, sources=sources, cases=cases)


def _anchor(state):
    order = state["before"]["order"]
    return state["sources"][order[-1]]["ref"] if order else None


def alternatives(state, case):
    refs = case["refs"]
    anchor = _anchor(state) if case["location"] == "review" else None
    common = dict(simulated=True, method=state["method"], inputDigest=state["inputDigest"],
                  groupDigest=case["groupDigest"])

    def confirmed(choice, keep):
        # Callers can edit an example without changing the trusted refs or its siblings.
        return dict(common, confirmed=True, choice=choice, keepRefs=copy.deepcopy(keep),
                    afterRef=copy.deepcopy(anchor))

    allowed = case["allowed"]
    if "keepAll" in allowed:
        yield confirmed("keepAll", refs)
    if "select" in allowed:
        for ref in refs:
            yield confirmed("select", [ref])
    if "reorder" in allowed:
        reordered = list(reversed(refs))
        if reordered != refs:
            yield confirmed("reorder", reordered)
    if "defer" in allowed:
        yield dict(common, confirmed=False, choice="defer", keepRefs=[], afterRef=None)


def _check_review_anchor(state, anchor):
    if state["before"]["order"]:
        if not any(anchor == state["sources"][key]["ref"]
                   for key in state["before"]["order"]):
            raise ValueError("invalidAnchor")
    elif anchor is not None:
        raise ValueError("unexpectedAnchor")


def validate_answer(state, case, answer):
    if set(answer) != ANSWER_FIELDS:
        raise ValueError("invalidFields")
    if answer["method"] != state["method"] or answer["inputDigest"] != state["inputDigest"]:
        raise ValueError("staleAnswer")
    if answer["simulated"] is not True or type(answer["confirmed"]) is not bool:
        raise ValueError("invalidConfirmation")
    choice = answer["choice"]
    if choice not in case["allowed"]:
        raise ValueError("invalidChoice")
    refs = case["refs"]
    # Reuse replay's exact keepAll/select/defer checks and anchor rule for pending groups.
    if case["location"] == "review" and choice in ("keepAll", "select", "defer"):
        replay.validate_answer(state, case, answer)
        return
    if choice == "defer":
        if answer["confirmed"] or answer["keepRefs"] != [] or answer["afterRef"] is not None:
            raise ValueError("invalidDeferral")
        return
    if not answer["confirmed"]:
        raise ValueError("missingConfirmation")
    keep = answer["keepRefs"]
    if choice == "keepAll":
        if keep != refs or answer["afterRef"] is not None:
            raise ValueError("invalidChoice")
        return
    if choice == "select":
        if case["location"] != "order" or len(refs) < 2:
            raise ValueError("invalidSelection")
        if not isinstance(keep, list) or len(keep) != 1 or keep[0] not in refs:
            raise ValueError("invalidSelection")
        if answer["afterRef"] is not None:
            raise ValueError("invalidAnchor")
        return
    if choice != "reorder":
        raise ValueError("invalidChoice")
    if (not isinstance(keep, list) or len(keep) != len(refs)
            or any(ref not in refs for ref in keep)
            or len({ref["segmentId"] for ref in keep}) != len(refs)):
        raise ValueError("invalidReorder")
    if keep == refs:
        raise ValueError("unchangedOrder")
    if case["location"] == "review":
        _check_review_anchor(state, answer["afterRef"])
    elif answer["afterRef"] is not None:
        raise ValueError("invalidAnchor")


def apply(state, answers):
    if not isinstance(answers, list):
        raise ValueError("expectedAnswerArray")
    cases = {case["groupDigest"]: case for case in state["cases"]}
    checked = {}
    for answer in answers:
        if not isinstance(answer, dict):
            raise ValueError("expectedAnswerObject")
        digest = answer.get("groupDigest")
        if not isinstance(digest, str) or digest not in cases or digest in checked:
            raise ValueError("unknownOrRepeatedGroup")
        validate_answer(state, cases[digest], answer)
        checked[digest] = answer

    before = state["before"]
    order = list(before["order"])
    drop = list(before["drop"])
    review_groups = [list(group) for group in before["review"]]
    insertions = {}

    review_cases = [case for case in state["cases"] if case["location"] == "review"]
    for case in review_cases:
        answer = checked.get(case["groupDigest"])
        if not answer or not answer["confirmed"]:
            continue
        members = [ref["segmentId"] for ref in case["refs"]]
        if members not in review_groups:
            raise ValueError("unknownReviewGroup")
        review_groups.remove(members)
        kept = [ref["segmentId"] for ref in answer["keepRefs"]]
        drop.extend(key for key in members if key not in kept)
        anchor = answer["afterRef"]["segmentId"] if answer["afterRef"] else None
        if anchor in insertions:
            raise ValueError("ambiguousInsertionOrder")
        insertions[anchor] = kept

    order_cases = [case for case in state["cases"] if case["location"] == "order"]
    active = []
    for case in order_cases:
        answer = checked.get(case["groupDigest"])
        if not answer or not answer["confirmed"] or answer["choice"] == "keepAll":
            continue
        members = [ref["segmentId"] for ref in case["refs"]]
        keep = [ref["segmentId"] for ref in answer["keepRefs"]]
        dropped = [key for key in members if key not in keep] if answer["choice"] == "select" else []
        active.append((case, answer, members, keep, dropped))
    for index, first in enumerate(active):
        for second in active[index + 1:]:
            if set(first[2]) & set(second[2]):
                raise ValueError("overlappingLocalCases")
    for case, answer, members, keep, dropped in active:
        if answer["choice"] == "select":
            if any(key not in order for key in members):
                raise ValueError("invalidSelection")
            for key in dropped:
                order.remove(key)
                drop.append(key)
        else:
            if any(key not in order for key in members):
                raise ValueError("invalidReorder")
            slots = sorted(order.index(key) for key in members)
            for slot, key in zip(slots, keep):
                order[slot] = key

    for case in order_cases:
        answer = checked.get(case["groupDigest"])
        if not answer or not answer["confirmed"]:
            continue
        members = [ref["segmentId"] for ref in case["refs"]]
        keep = [ref["segmentId"] for ref in answer["keepRefs"]]
        if answer["choice"] == "select":
            if keep[0] not in order or any(key in order for key in members if key not in keep):
                raise ValueError("conflictingLocalOrder")
        elif not all(key in order for key in members) or \
                [key for key in order if key in members] != keep:
            raise ValueError("conflictingLocalOrder")

    for anchor in insertions:
        if anchor is not None and anchor not in order:
            raise ValueError("anchorMissing")
    final_order = list(insertions.get(None, []))
    for key in order:
        final_order.append(key)
        final_order.extend(insertions.get(key, []))
    after = dict(order=final_order, drop=drop, review=review_groups)
    director.validate(after, state["sources"])

    pending, moot = [], []
    for case in state["cases"]:
        answer = checked.get(case["groupDigest"])
        if answer and answer["confirmed"]:
            continue
        members = [ref["segmentId"] for ref in case["refs"]]
        if case["location"] == "order" and any(key not in final_order for key in members):
            moot.append(case["caseId"])
        else:
            pending.append(case["caseId"])
    changes, order_changes = [], []
    for case in state["cases"]:
        answer = checked.get(case["groupDigest"])
        if not answer or not answer["confirmed"]:
            continue
        members = [ref["segmentId"] for ref in case["refs"]]
        if case["location"] == "review":
            for key in members:
                changes.append(dict(segmentId=key, before="review",
                                    after="keep" if key in final_order else "drop"))
        elif answer["choice"] == "select":
            for key in members:
                if key not in final_order:
                    changes.append(dict(segmentId=key, before="keep", after="drop"))
        if answer["choice"] == "reorder":
            if case["location"] == "order":
                old = [key for key in before["order"] if key in members]
                new = [key for key in final_order if key in members]
            else:
                old = members
                new = [ref["segmentId"] for ref in answer["keepRefs"]]
            order_changes.append(dict(caseId=case["caseId"], before=old, after=new))
    return dict(after=after, changes=changes, orderChanges=order_changes,
                pending=pending, moot=moot,
                status="needsReview" if pending else "replayed")


def run(rows, case_id, answers=None, *, demo=False, base="polarity"):
    state = build_state(rows, case_id, base)
    if demo:
        if answers is not None:
            raise ValueError("demoTakesNoAnswers")
        examples = []
        for case in state["cases"]:
            for answer in alternatives(state, case):
                result = apply(state, [answer])
                examples.append(dict(answer=answer, **result))
        return dict(state, examples=examples)
    answers = [] if answers is None else answers
    return dict(state, answers=answers, **apply(state, answers))


def list_cases(rows, base="polarity"):
    result = []
    for key in rows:
        state = build_state(rows, key, base)
        result.append(dict(id=key, method=state["method"], base=base,
                           inputDigest=state["inputDigest"], before=state["before"],
                           cases=state["cases"]))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", required=True, type=Path, help="UTF-8 input JSONL only")
    parser.add_argument("--base", choices=BASES, default="polarity")
    parser.add_argument("--case", help="input row id for local review")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--cases", action="store_true", help="list local review cases for every row")
    mode.add_argument("--demo", action="store_true", help="show alternatives for --case")
    mode.add_argument("--stdin", action="store_true", help="read a JSON answer array for --case")
    args = parser.parse_args()
    if args.case is not None and not (args.demo or args.stdin):
        parser.error("--case requires --demo or --stdin")
    try:
        check_frozen()
        rows = director.read_inputs(args.inputs)
        if not rows:
            raise ValueError("emptyInput")
        if args.cases:
            lines = [json.dumps(item, ensure_ascii=False) for item in list_cases(rows, args.base)]
            sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf8"))
            return 0
        if args.demo or args.stdin:
            if not args.case:
                parser.error("--case is required with --demo or --stdin")
            answers = None
            if args.stdin:
                answers = load_json(sys.stdin.buffer.read().decode("utf8"))
                if not isinstance(answers, list):
                    raise ValueError("expectedAnswerArray")
            result = run(rows, args.case, answers, demo=args.demo, base=args.base)
            sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode())
            return 3 if result.get("status") == "needsReview" else 0
        lines = []
        for key in rows:
            plan = build_state(rows, key, args.base)["before"]
            lines.append(json.dumps(dict(id=key, **plan), ensure_ascii=False))
        sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf8"))
        return 0
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
