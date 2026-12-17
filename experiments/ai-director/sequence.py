"""Offline evidence-constrained ordering. Selection and review membership are fixed."""
import argparse
import hashlib
import json
import re
import sys
from itertools import combinations
from pathlib import Path

import director
import polarity
import shuffle

POLARITY_SHA256 = "340651105fa31ca722e866cfb7e2fcb96665266fb0e53c5d836f82a9aae33df1"
BASES = (*shuffle.METHODS, "polarity")
LOCK = re.compile(r"原顺序|原有顺序|原序|上传顺序|保持顺序|不要重排|不(?:要|得)改动?顺序|只删")
SEPARATE = re.compile(r"不同(?:主题|话题|案例|说话人|场景|岗位)|各自的|分别讲|互不相关")
ROLES = {
    "引述": r"^(?:有人(?:说|认为|觉得)|有(?:位|个)?同学说|常听人说|他们说|朋友说|老师说|网上有人说)",
    "反驳": r"^(?:(?:但是?|不过)[，,]?)?我(?:并)?不(?:同意|赞成|认同)(?:这(?:个说法|一点|种说法|种观点))?(?:[，。！,!.]|$)",
    "条件": r"^(?:如果|若是|假如|只要|只有|前提是|条件是)",
    "例外": r"^(?:否则|不然|反之|例外是|但有个例外)",
    "结论": r"^(?:结论是|我的结论|因此|所以|由此可见)",
    "建议": r"^(?:我(?:的)?建议|我的做法是|我推荐)",
    "限定": r"^(?:不过[，,]?|但是?[，,]?)?(?:这条建议|这个建议|这个做法|这(?:个方法|一招|一点)?只适用)",
    "补充": r"^(?:再)?补充",
    "更正": r"^(?:刚才(?:的)?数字说错了|更正一下|纠正一下)",
    "问题": r"[?？]$",
    "总结": r"^(?:最后[，,]|总结一下|总之[，,])",
}
ALIASES = {"引用": "引述", "原话": "引述", "反对": "反驳", "前提": "条件", "限制": "限定", "提问": "问题",
           "适用条件": "限定", "补充说明": "补充", "结尾": "总结"}
REFERENCE = re.compile(r"^(?:关于)?(?:刚才|前面|上面)(?:说|提)到?的(?:[“「](.{2,24}?)[”」]|([\w]{2,12})[，,])")
CORRECTION = re.compile(r"^(?:更正|纠正)(?:一下)?[，,]不是([\w]{2,16})[，,](?:而|应该)?是")


def step_rank(text):
    if re.search(r"[？?]|步[，,]?(?:是不是|是否)|吗[。]?$", text):
        return None
    normalized = re.sub(r"^(?:再)?补充一下[，,]?", "补充", text)
    step = director.STEP.match(normalized)
    if step:
        number, supplement = director.rank(normalized)
        return number, supplement or normalized[step.end():].startswith(("的补充", "补充"))
    return None


def instructions(brief):
    """Accept explicit ordered lists and simple 先…再… instructions only."""
    for part in re.split("[。；;！]", brief):
        part = part.strip()
        match = re.fullmatch(r"(?:请)?按(?:照)?(.+?)(?:的)?顺序(?:讲|说|介绍)?", part)
        if match:
            yield match[1].split("、")
        elif re.match(r"^(?:请)?先", part):
            topics = re.split(r"[，,]?(?:再|然后|最后|后(?=讲|说|谈|介绍|引述|反驳))", part.split("先", 1)[1])
            if len(topics) > 1 and all(not re.search("[，,]", topic) for topic in topics):
                yield [re.sub(r"^(?:讲讲|说说|讲|说|谈|介绍|展示|说明|给出|给)", "", t) for t in topics]


def evidence(data, brief):
    roles = {name: [k for k, text in data.items() if re.search(pattern, text)
                    and (name == "问题" or not text.endswith(("?", "？")))]
             for name, pattern in ROLES.items()}

    def single(keys):
        return keys[0] if len(keys) == 1 else None

    def topic(label):
        if len(label) < 2:
            return None
        name = ALIASES.get(label, label)
        if name in roles:
            return single(roles[name])
        if director.STEP.fullmatch(label):
            return single([k for k, text in data.items() if text.startswith(label)])
        literal = re.compile(r"(?<![不没])" + re.escape(label))
        return single([k for k, text in data.items() if literal.search(text)])

    for labels in instructions(brief):
        anchors = [topic(t) for t in labels]
        if len(labels) >= 3 and labels[0] in ("提问", "问题") and labels[-1] in ("总结", "结尾"):
            for key in data:
                if anchors[0] and anchors[0] != key:
                    yield anchors[0], key, "opening"
                if anchors[-1] and key not in (anchors[0], anchors[-1]):
                    yield key, anchors[-1], "closing"
        for a, b in zip(anchors, anchors[1:]):
            if a and b and a != b:
                yield a, b, "brief"

    if SEPARATE.search(brief):
        return
    steps = {k: rank for k, t in data.items() if (rank := step_rank(t))}
    descending = re.search(r"(?:^|[。；，])(?:请)?按(?:照)?步骤(?:倒序|逆序)", brief)
    for a, b in combinations(steps, 2):
        if steps[a] != steps[b]:
            first, second = (a, b) if steps[a] < steps[b] else (b, a)
            if steps[a][0] == steps[b][0]:
                yield first, second, "supplement"
            elif descending:
                yield second, first, "descendingSteps"
            else:
                yield first, second, "step"

    for source, reply, rule in (("引述", "反驳", "rebuttal"), ("条件", "例外", "alternative"),
                                ("建议", "限定", "qualification")):
        a = single(roles[source])
        if a:
            for b in roles[reply]:
                if a != b:
                    yield a, b, rule

    corrections = [(i, j) for kind, i, j in shuffle.number_pairs(data) if kind == "correction"]
    if len(corrections) == 1 and not re.search("不同|分别|各自", brief):
        yield *corrections[0], "correction"
    for b, text in data.items():
        ref, fix = REFERENCE.match(text), CORRECTION.match(text)
        if ref or fix:
            phrase = (ref[1] or ref[2]) if ref else fix[1]
            a = single([k for k, t in data.items() if k != b and phrase in t and not REFERENCE.match(t)
                        and not CORRECTION.match(t) and not t.endswith(("？", "?"))
                        and not (fix and polarity.NEGATIVE.search(t))])
            if a:
                yield a, b, "reference" if ref else "correction"


def closure(keys, edges):
    reach = {k: set() for k in keys}
    for a, b in edges:
        reach[a].add(b)
    for via in keys:
        for key in keys:
            if via in reach[key]:
                reach[key].update(reach[via])
    return reach


def resolve(order, edges, locked):
    """Never cross an unrelated pair to satisfy a distant constraint."""
    direct = [(a, b) for a, b, _ in edges]
    raw = closure(order, direct)
    cyclic = {k for k in order if k in raw[k]}
    reach = closure(order, ((a, b) for a, b in direct if a not in cyclic and b not in cyclic))
    # Unproved pairs keep their relative positions as a constraint, never as evidence.
    preferred = [(b, a) if a in reach[b] else (a, b) for a, b in combinations(order, 2)]
    graph = closure(order, preferred)
    # In a complete directed graph, mutually reachable nodes tie. Preserve the entire
    # tied block when moving a segment would reverse an unsupported pair.
    def predecessors(key):
        return sum(key in graph[p] and p not in graph[key] for p in order)

    result = list(order) if locked else sorted(order, key=predecessors)
    uncertain = []
    for a, b in combinations(order, 2):
        if a in cyclic or b in cyclic:
            reason = "cycle"
        elif locked and a in reach[b]:
            reason = "locked"
        elif a not in reach[b] and b not in reach[a]:
            reason = "unknown"
        elif b in graph[a] and a in graph[b]:
            reason = "blocked"
        else:
            continue
        uncertain.append(dict(pair=[a, b], reason=reason))
    return result, uncertain


def recover(segments, brief, base):
    director.validate(base, segments)
    before = base["order"]
    data = {key: segments[key].strip() for key in before}
    edges = list(evidence(data, brief))
    locked = bool(LOCK.search(brief))
    order, uncertain = resolve(before, edges, locked)
    plan = base | {"order": order}
    director.validate(plan, segments)
    return dict(before=before, plan=plan, locked=locked, uncertain=uncertain,
                edges=[dict(first=a, second=b, rule=rule) for a, b, rule in edges])


def inspect_order(segments, brief, base="B1"):
    if base not in BASES:
        raise ValueError("unknownBase")
    plan = (polarity.decide(segments, brief) if base == "polarity"
            else shuffle.decide(segments, brief)[base])
    return recover(segments, brief, plan)


def decide(segments, brief, base="B1"):
    return inspect_order(segments, brief, base)["plan"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", required=True, type=Path)
    parser.add_argument("--base", choices=BASES, default="B1")
    parser.add_argument("--audit", action="store_true")
    args = parser.parse_args()
    try:
        for module, expected in ((director, polarity.B1_SHA256), (shuffle, polarity.SHUFFLE_SHA256),
                                 (polarity, POLARITY_SHA256)):
            if hashlib.sha256(Path(module.__file__).read_bytes()).hexdigest() != expected:
                parser.error("baselineMismatch")
        rows = director.read_inputs(args.inputs)
        if not rows:
            parser.error("emptyInput")
        lines = []
        for key, (data, brief, _) in rows.items():
            audit = inspect_order(data, brief, args.base)
            record = dict(base=args.base, **audit) if args.audit else audit["plan"]
            lines.append(json.dumps(dict(id=key, **record), ensure_ascii=False))
    except (KeyError, TypeError, ValueError, OSError) as exc:
        parser.error(type(exc).__name__)
    sys.stdout.buffer.write(("\n".join(lines) + "\n").encode("utf8"))


if __name__ == "__main__":
    main()
