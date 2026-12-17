"""Offline semantic reconciliation on top of the frozen e4dd26a sequence layer.

Only local text and brief cues are used. No model, service, scorer, label or
private input is read. Selection disagreements that cannot be settled from the
utterance text stay in their own local review group or keep their baseline
decision. The frozen B1/guarded/polarity/sequence modules are never modified.
"""
import argparse
import hashlib
import json
import re
import sys
from itertools import combinations
from pathlib import Path

import director
import polarity
import review
import sequence
import shuffle

SEQUENCE_SHA256 = "b90ecf341375b003fbc135498198a044e3ed284aa93cb1c3416ad563a3cabd58"
REVIEW_SHA256 = "cba203106fe0fa64fe9d1015ed62931095d928fb8b877689b72cd1928affc1b1"
BASES = sequence.BASES

SUPPLEMENT = re.compile(
    r"^(?:再|另外|额外|顺带|最后|然后)?"
    r"(?:补充|补一句|补一条|补录|追加|还有一点|还有一点就是|补一点)"
)
ECHO = re.compile(
    r"^(?:真的|确实|再说一次|再强调一次|重申一遍|再重复一次)"
    r"[，,]?(不[\u4e00-\u9fff]{1,4})[。！!]?$"
)
NEGATED_MARK = re.compile(
    r"(?:别点|不要点|别急着?|不要|不用|不能|切勿|千万别)"
    r"[^，。！？]{0,8}(?:重新来|重新开始|这句说反了|这段作废|等我一下|试音)"
)
KEEP_ALL = re.compile(
    r"两遍都保留|都保留|全部保留|保留原话|保留两遍|保留重复原话|"
    r"不要替我选|不替我选|不要自动选|并列保留|不要删除"
)
QUOTE = re.compile(sequence.ROLES["引述"])
REBUTTAL = re.compile(sequence.ROLES["反驳"])
CONDITION = re.compile(sequence.ROLES["条件"])
EXCEPTION = re.compile(sequence.ROLES["例外"])
QUESTION = re.compile(sequence.ROLES["问题"])
STEP_GROUPS = {
    "步骤": "steps", "主句": "steps", "正文": "steps", "主体": "steps",
    "补充": "supplements", "补录": "supplements", "新增补录": "supplements",
    "附加": "supplements", "附言": "supplements",
}


def question(text):
    return bool(QUESTION.search(text.strip()))


def is_supplement(text):
    return bool(SUPPLEMENT.match(text.strip()))


def fake_restart(text):
    """A restart marker that is itself negated or quoted as instruction content."""
    return bool(director.MARK.search(text) and NEGATED_MARK.search(text))


def emphasis_pair(first, second):
    """Return (full, echo) when one is a short explicit emphasis echo."""
    for full, echo in ((first, second), (second, first)):
        match = ECHO.fullmatch(echo.strip())
        if not match:
            continue
        phrase = match[1]
        if full.strip().startswith("我" + phrase) and len(director.clean(full)) > len(phrase) + 1:
            return full, echo
    return None


def _strip_one_negative(text):
    for negative in ("没有", "不", "没", "未"):
        if negative in text:
            return text.replace(negative, "", 1)
    return None


def qa_pair(question_text, assertion_text):
    """A direct question and an assertion sharing the same proposition."""
    if not question(question_text) or question(assertion_text):
        return False
    if QUOTE.search(question_text) or QUOTE.search(assertion_text):
        return False
    core = re.sub(r"[?？]+$", "", question_text.strip()).strip()
    core = re.sub(r"(?:吗|么|呢)$", "", core).strip()
    prop = director.clean(core)
    claim = director.clean(assertion_text)
    if not prop or not claim:
        return False
    if prop.startswith("是否"):
        prop = prop[2:]
        if not prop:
            return False
    if claim == prop:
        return True
    return _strip_one_negative(claim) == prop


def _classify_review_group(group, segments):
    """Return a release reason only when every member forms one safe relation."""
    texts = {key: segments[key].strip() for key in group}
    quotes = [key for key in group if QUOTE.search(texts[key])]
    replies = [key for key in group if REBUTTAL.search(texts[key])]
    conditions = [key for key in group if CONDITION.search(texts[key])]
    exceptions = [key for key in group if EXCEPTION.search(texts[key])]

    if len(group) == 1:
        key = group[0]
        text = texts[key]
        if fake_restart(text) or (is_supplement(text) and not director.MARK.search(text)):
            return "supplementOrNegatedRestart"
        return None
    if len(quotes) == 1 and len(replies) >= 1 and len(quotes) + len(replies) == len(group):
        return "quoteRebuttal"
    if len(conditions) == 1 and len(exceptions) >= 1 and len(conditions) + len(exceptions) == len(group):
        return "conditionAlternative"
    if len(group) == 2:
        a, b = group
        if emphasis_pair(texts[a], texts[b]):
            return "emphasis"
        if qa_pair(texts[a], texts[b]) or qa_pair(texts[b], texts[a]):
            return "questionAnswer"
    questions = [key for key in group if question(texts[key])]
    if len(questions) == 1 and len(group) > 1:
        rest = [key for key in group if key != questions[0]]
        if all(qa_pair(texts[questions[0]], texts[key]) for key in rest):
            return "questionAnswer"
    return None


def _release_drop(key, reasons, segments, brief):
    text = segments[key].strip()
    reason = reasons.get(key, "")
    if reason == "restart" and fake_restart(text):
        return "negatedRestart"
    if reason.startswith("similar_to:") and KEEP_ALL.search(brief):
        return "explicitKeepAll"
    return None


def _insert_released(segments, order, released):
    """Place restored segments near their original neighbours, keeping base order."""
    merged = list(order)
    for key in segments:
        if key not in released:
            continue
        ids = list(segments)
        index = ids.index(key)
        previous = next((ids[i] for i in range(index - 1, -1, -1) if ids[i] in merged), None)
        following = next((ids[i] for i in range(index + 1, len(ids)) if ids[i] in merged), None)
        if previous is not None:
            merged.insert(merged.index(previous) + 1, key)
        elif following is not None:
            merged.insert(merged.index(following), key)
        else:
            merged.append(key)
    return merged


def _category_keys(label, data):
    category = STEP_GROUPS.get(label)
    if category == "steps":
        return [key for key, text in data.items()
                if (match := director.STEP.match(text)) and not match[1]]
    if category == "supplements":
        return [key for key, text in data.items() if is_supplement(text)]
    return []


def _semantic_edges(data, brief):
    edges = []

    def add(first, second, rule):
        if first != second and first in data and second in data:
            edges.append((first, second, rule))

    for a, b in combinations(data, 2):
        pair = emphasis_pair(data[a], data[b])
        if pair:
            if pair[0] == data[a]:
                add(a, b, "emphasis")
            else:
                add(b, a, "emphasis")
        if question(data[a]) and not question(data[b]) and qa_pair(data[a], data[b]):
            add(a, b, "questionAnswer")
        if question(data[b]) and not question(data[a]) and qa_pair(data[b], data[a]):
            add(b, a, "questionAnswer")

    for labels in sequence.instructions(brief):
        groups = [_category_keys(label, data) for label in labels]
        if len(groups) >= 2 and all(groups):
            for left, right in zip(groups, groups[1:]):
                if set(left) & set(right):
                    continue
                for a in left:
                    for b in right:
                        add(a, b, "briefGroup")
    return edges


def _combined_edges(segments, brief, order):
    data = {key: segments[key].strip() for key in order}
    edges = list(sequence.evidence(data, brief))
    edges.extend(_semantic_edges(data, brief))
    unique, seen = [], set()
    for a, b, rule in edges:
        if a in data and b in data and a != b and (a, b) not in seen:
            seen.add((a, b))
            unique.append((a, b, rule))
    return data, unique


def inspect_order(segments, brief, base="polarity"):
    if base not in BASES:
        raise ValueError("unknownBase")
    frozen = shuffle.decide(segments, brief)
    base_plan = polarity.decide(segments, brief) if base == "polarity" else frozen[base]
    base_plan = dict(base_plan)
    before = {
        "order": list(base_plan["order"]),
        "drop": list(base_plan["drop"]),
        "review": [list(group) for group in base_plan["review"]],
    }
    baseline = {
        "order": list(base_plan["order"]),
        "drop": list(base_plan["drop"]),
        "review": [list(group) for group in base_plan["review"]],
    }
    recovered = sequence.recover(segments, brief, base_plan)
    order = list(recovered["plan"]["order"])
    remaining_drop = list(base_plan["drop"])
    review_groups = [list(group) for group in base_plan["review"]]

    released = []
    kept_review = []
    for group in review_groups:
        reason = _classify_review_group(group, segments)
        if reason:
            released.extend(group)
        else:
            kept_review.append(group)

    kept_drop = []
    for key in remaining_drop:
        reason = _release_drop(key, frozen["dropReasons"], segments, brief)
        if reason:
            released.append(key)
        else:
            kept_drop.append(key)

    release_set = set(released)
    released = [key for key in segments if key in release_set]
    locked = bool(sequence.LOCK.search(brief))
    if released:
        if locked:
            # Explicit keep-order instruction applies to the original input order.
            merged = [key for key in segments if key in set(order) | release_set]
        else:
            merged = _insert_released(segments, order, release_set)
    else:
        merged = list(order)

    data, edges = _combined_edges(segments, brief, merged)
    final_order, uncertain = sequence.resolve(merged, edges, locked)
    plan = {"order": final_order, "drop": kept_drop, "review": kept_review}
    director.validate(plan, segments)
    return {
        "base": base,
        "before": before,
        "baseline": baseline,
        "released": released,
        "edges": [dict(first=a, second=b, rule=rule) for a, b, rule in edges],
        "uncertain": uncertain,
        "plan": plan,
    }


def inspect(segments, brief, base="polarity"):
    return inspect_order(segments, brief, base)


def decide(segments, brief, base="polarity"):
    return inspect_order(segments, brief, base)["plan"]


def review_refs(rows, case, plan):
    segments, brief, digest = rows[case]
    return [review.source_ref(case, digest, key, segments[key])
            for group in plan["review"] for key in group]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", required=True, type=Path)
    parser.add_argument("--base", choices=BASES, default="polarity")
    parser.add_argument("--audit", action="store_true")
    args = parser.parse_args()
    try:
        for module, expected in (
            (director, polarity.B1_SHA256),
            (shuffle, polarity.SHUFFLE_SHA256),
            (polarity, sequence.POLARITY_SHA256),
            (sequence, SEQUENCE_SHA256),
            (review, REVIEW_SHA256),
        ):
            if hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest() != expected:
                parser.error("baselineMismatch")
        rows = director.read_inputs(args.inputs)
        if not rows:
            parser.error("emptyInput")
        lines = []
        for key, (data, brief, _) in rows.items():
            audit = inspect_order(data, brief, args.base)
            if args.audit:
                record = dict(base=audit["base"], before=audit["before"], plan=audit["plan"],
                              baseline=audit["baseline"], released=audit["released"],
                              edges=audit["edges"], uncertain=audit["uncertain"],
                              reviewRefs=review_refs(rows, key, audit["plan"]))
                lines.append(json.dumps(dict(id=key, **record), ensure_ascii=False))
            else:
                lines.append(json.dumps(dict(id=key, **audit["plan"]), ensure_ascii=False))
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.error(type(exc).__name__)
    sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf8"))


if __name__ == "__main__":
    main()
