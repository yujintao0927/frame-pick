"""Offline comparison candidate. Group opposing assertions without choosing a side."""
import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import director
import shuffle
from clips import B1_SHA256
from replay import SHUFFLE_SHA256


NON_ASSERTION = re.compile(
    r"""[?？“”「」『』"'：:…]|吗|呢|吧|是否|能否|可否|有没有|是不是|能不能|"""
    r"么$|为何|为什么|怎么|难道|说|认为|表示|声称|可能|也许|或许|不一定|假设"
)
SEPARATE_SPEAKERS = re.compile(r"(?:两位|两名|两人|多人|不同的人)[^，。]{0,12}(?:讲|说|分享|描述)[^，。]{0,6}各自")
NEGATIVE = re.compile(r"不|没|未|无需|无须|禁止|并非")
PREDICATE = re.compile(
    r"不(?P<verb>允许|接受|要求|需要|支持|提供|开放|可以|符合|同意|建议|推荐|包含|"
    r"承认|认可|属于|适用|参加|算|会|是|能)"
    r"|(?:没有|没|未)(?P<event>收到|拿到|获得|通过|被录取|入选|提交|完成|报名|签约|入职|转正)"
    r"|没有|禁止|无需|无须"
)


def assertion(text):
    text = text.strip().rstrip("。！!.")
    if NON_ASSERTION.search(text) or re.search(r"[。！!；;]", text):
        return None
    return text


def counterparts(text):
    """Only change one predicate in the final clause. Keep every other character."""
    match = PREDICATE.search(text)
    if not match:
        return
    prefix, suffix = text[:match.start()], text[match.end():]
    if NEGATIVE.search(prefix + suffix) or re.search("[，,]", suffix):
        return
    if re.search(r"(如果|若|假如|只要|除非|要是)[^，,]*$", prefix):
        return
    if match["event"]:
        forms = (match["event"], match["event"] + "了")
    elif match["verb"]:
        forms = ("能", "可以") if match[0] == "不能" else (match["verb"],)
    else:
        forms = {"没有": ("有",), "禁止": ("允许", "可以"),
                 "无需": ("需要",), "无须": ("需要",)}[match[0]]
    for form in forms:
        yield prefix + form + suffix


def conflicts(segments, brief):
    by_text = defaultdict(list)
    separate = SEPARATE_SPEAKERS.search(brief)
    for key, text in segments.items():
        claim = assertion(text)
        if claim and not (separate and claim.startswith("我")):
            by_text[claim].append(key)
    for claim, negatives in by_text.items():
        for other in counterparts(claim):
            if other in by_text:
                yield negatives + by_text[other]


def decide(segments, brief):
    frozen = shuffle.decide(segments, brief)
    plan = frozen["guarded"]
    pairs = list(conflicts(segments, brief))
    if not pairs:
        return plan

    # Preserve existing groups and follow the same take dependencies as guarded.
    links = defaultdict(set)
    seeds = plan["review"] + pairs
    for group in seeds:
        for key in group:
            links[key].add(group[0])
            links[group[0]].add(key)
    for key, reason in frozen["dropReasons"].items():
        _, sep, peer = reason.partition(":")
        if sep:
            links[key].add(peer)
            links[peer].add(key)

    held, groups = set(), []
    for group in seeds:
        if group[0] in held:
            continue
        members, stack = set(), [group[0]]
        while stack:
            key = stack.pop()
            if key not in members:
                members.add(key)
                stack.extend(links[key] - members)
        held.update(members)
        groups.append([key for key in segments if key in members])
    result = {field: [key for key in plan[field] if key not in held] for field in ("order", "drop")}
    result["review"] = groups
    director.validate(result, segments)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", required=True, type=Path, help="UTF-8 input JSONL only")
    args = parser.parse_args()
    try:
        for module, expected in ((director, B1_SHA256), (shuffle, SHUFFLE_SHA256)):
            if hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest() != expected:
                parser.error("baselineMismatch")
        rows = director.read_inputs(args.inputs)
        if not rows:
            parser.error("emptyInput")
        lines = [json.dumps(dict(id=key, **decide(segments, brief)), ensure_ascii=False)
                 for key, (segments, brief, _) in rows.items()]
    except (ValueError, TypeError, KeyError, OSError) as exc:
        parser.error(type(exc).__name__)
    sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf8"))


if __name__ == "__main__":
    main()
