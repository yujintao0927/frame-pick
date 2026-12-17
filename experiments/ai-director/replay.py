"""Replay simulated whole-utterance choices against one frozen offline plan."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import director
import review
import shuffle
from clips import B1_SHA256, load_json

SHUFFLE_SHA256 = "ce72201ac95c452b6ffa1e956c76dbfe8200b7b15ec261c6483a0f1824f21b9b"


def snapshot(rows, case, method):
    if method not in shuffle.METHODS or case not in rows:
        raise ValueError("unknownMethodOrInput")
    for module, expected in ((director, B1_SHA256), (shuffle, SHUFFLE_SHA256)):
        if hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest() != expected:
            raise ValueError("baselineMismatch")
    segments, brief, digest = rows[case]
    before = shuffle.decide(segments, brief)[method]
    sources = {key: dict(text=text, ref=review.source_ref(case, digest, key, text))
               for key, text in segments.items()}
    groups = []
    for group in before["review"]:
        refs = [sources[k]["ref"] for k in group]
        identity = json.dumps([method, before, refs], sort_keys=True, separators=(",", ":"))
        groups.append(dict(groupDigest=hashlib.sha256(identity.encode()).hexdigest(), refs=refs))
    return dict(simulated=True, id=case, method=method, inputDigest=digest, brief=brief,
                sources=sources, before=before, groups=groups)


def alternatives(state, group):
    """Each example starts afresh. The last kept utterance is a simulated anchor."""
    refs = group["refs"]
    order = state["before"]["order"]
    anchor = state["sources"][order[-1]]["ref"] if order else None
    common = dict(simulated=True, method=state["method"], inputDigest=state["inputDigest"],
                  groupDigest=group["groupDigest"])
    if len(refs) > 1:
        for ref in refs:
            yield dict(common, confirmed=True, choice="select", keepRefs=[ref], afterRef=anchor)
    yield dict(common, confirmed=True, choice="keepAll", keepRefs=refs, afterRef=anchor)
    yield dict(common, confirmed=False, choice="defer", keepRefs=[], afterRef=None)


def validate_answer(state, group, answer):
    if set(answer) != {"simulated", "method", "inputDigest", "groupDigest", "confirmed",
                       "choice", "keepRefs", "afterRef"}:
        raise ValueError("invalidFields")
    if answer["method"] != state["method"] or answer["inputDigest"] != state["inputDigest"]:
        raise ValueError("staleAnswer")
    if answer["simulated"] is not True or type(answer["confirmed"]) is not bool:
        raise ValueError("invalidConfirmation")
    choice, keep, refs = answer["choice"], answer["keepRefs"], group["refs"]
    if choice == "defer":
        if answer["confirmed"] or keep != [] or answer["afterRef"] is not None:
            raise ValueError("invalidDeferral")
        return
    if not answer["confirmed"]:
        raise ValueError("missingConfirmation")
    if choice == "select":
        if len(refs) < 2 or not isinstance(keep, list) or len(keep) != 1 or keep[0] not in refs:
            raise ValueError("invalidSelection")
    elif choice != "keepAll" or keep != refs:
        raise ValueError("invalidChoice")

    anchor = answer["afterRef"]
    if state["before"]["order"]:
        if not any(anchor == state["sources"][key]["ref"] for key in state["before"]["order"]):
            raise ValueError("invalidAnchor")
    elif anchor is not None:
        raise ValueError("unexpectedAnchor")


def apply(state, answers):
    if not isinstance(answers, list):
        raise ValueError("expectedAnswerArray")
    groups = {g["groupDigest"]: g for g in state["groups"]}
    checked = {}
    insertions = {}
    for answer in answers:
        if not isinstance(answer, dict):
            raise ValueError("expectedAnswerObject")
        digest = answer.get("groupDigest")
        if not isinstance(digest, str) or digest not in groups or digest in checked:
            raise ValueError("unknownOrRepeatedGroup")
        validate_answer(state, groups[digest], answer)
        checked[digest] = answer
        if answer["confirmed"]:
            ref = answer["afterRef"]
            anchor = ref["segmentId"] if ref else None
            if anchor in insertions:
                raise ValueError("ambiguousInsertionOrder")
            insertions[anchor] = [r["segmentId"] for r in answer["keepRefs"]]

    before = state["before"]
    order = list(insertions.get(None, []))
    for key in before["order"]:
        order.append(key)
        order.extend(insertions.get(key, []))
    after = dict(order=order, drop=before["drop"].copy(), review=[])
    changes = []
    for digest, group in groups.items():
        members = [ref["segmentId"] for ref in group["refs"]]
        if digest not in checked or not checked[digest]["confirmed"]:
            after["review"].append(members)
            continue
        for key in members:
            if key not in order:
                after["drop"].append(key)
            changes.append(dict(segmentId=key, before="review", after="keep" if key in order else "drop"))
    director.validate(after, state["sources"])
    return dict(after=after, changes=changes, status="needsReview" if after["review"] else "replayed")


def run(rows, case, answers=None, *, demo=False, method="guarded"):
    state = snapshot(rows, case, method)
    if demo:
        if answers is not None:
            raise ValueError("demoTakesNoAnswers")
        examples = [dict(answer=a, **apply(state, [a])) for group in state["groups"]
                    for a in alternatives(state, group)]
        return dict(state, examples=examples)
    answers = [] if answers is None else answers
    return dict(state, answers=answers, **apply(state, answers))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case")
    parser.add_argument("--method", choices=shuffle.METHODS, default="guarded")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true")
    mode.add_argument("--stdin", action="store_true", help="read a JSON array of simulated answers")
    args = parser.parse_args()
    try:
        rows = director.read_inputs(director.INPUT)
        extra = director.read_inputs(shuffle.EXTRA)
        if rows.keys() & extra.keys():
            raise ValueError("ambiguousInput")
        answers = None
        if args.stdin:
            answers = load_json(sys.stdin.buffer.read().decode("utf8"))
            if not isinstance(answers, list):
                raise ValueError("expectedAnswerArray")
        result = run(rows | extra, args.case, answers, demo=args.demo, method=args.method)
    except (ValueError, OSError, KeyError, TypeError) as exc:
        parser.error(str(exc))
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode())
    return 3 if result.get("status") == "needsReview" else 0


if __name__ == "__main__":
    sys.exit(main())
