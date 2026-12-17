"""Read-only review of frozen B1 decisions against local synthetic transcripts."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import director
from clips import B1_SHA256, load_json

# Only quote explicit clause openings. A character inside 特别 or 未来 is not evidence.
NEGATIVE = re.compile(r"(?:^|[，。！？,!?])\s*(?:我|你|他|她|大家|我们)?(不建议|不同意|不支持|不赞成|不要|没有)")


def source_ref(case, digest, key, text):
    pair = json.dumps([key, text], ensure_ascii=False, separators=(",", ":")).encode()
    return dict(inputId=case, inputDigest=digest, segmentId=key,
                segmentDigest=hashlib.sha256(pair).hexdigest())


def resolve_ref(rows, ref):
    """Return the original whole utterance only if the reference still matches."""
    if not isinstance(ref, dict) or not all(isinstance(ref.get(k), str)
                                            for k in ("inputId", "segmentId")):
        raise ValueError("invalidReference")
    case, key = ref["inputId"], ref["segmentId"]
    if case not in rows or key not in rows[case][0]:
        raise ValueError("unknownSource")
    segments, _, digest = rows[case]
    if ref != source_ref(case, digest, key, segments[key]):
        raise ValueError("staleSource")
    return segments[key]


def dropped(key, text, metadata, segments):
    rule, _, peer = metadata["dropReasons"][key].partition(":")
    if rule == "restart":
        cue = director.MARK.search(text)[0].rstrip("，。！")
        return rule, [], f"「{cue}」命中试音或重来规则。", "没有指定替代段，正常口播也可能出现这类措辞。"
    if rule == "corrected_by":
        return rule, [peer], f"{peer} 明说数字更正，B1 用更正句替换旧句。", "未独立核实事实。"
    if rule == "completed_by":
        return rule, [peer], f"本段以省略号结尾，去标点后是 {peer} 的较短前缀。", "省略号不能证明说话中断。"
    if rule != "similar_to" or not director.duplicate(segments[peer], text):
        raise ValueError("invalidReason")
    x, y = [director.clean(director.STEP.sub("", t)) for t in (text, segments[peer])]
    if x == y:
        match = "去掉步骤和标点后相同"
    else:
        verb = y[:2] if x.startswith("把") else x[:2]
        match = f"规则将动宾句和把字句中的「{verb}」及其对象判为匹配"
    ids = list(segments)
    choice = f"{peer} 在输入中排第 {ids.index(peer)+1}，{key} 排第 {ids.index(key)+1}，本次比较舍弃后者。"
    if peer in metadata["dropReasons"]:
        choice += f"{peer} 最终也未入选，另见该段记录。"
    return (rule, [peer], f"与 {peer} 同一步，{match}。{choice}",
            "仅推断为重复表达。没有音画证据判断哪遍说得更好。")


def kept(key, segments, brief, order, reasons):
    text = segments[key]
    step = director.STEP.match(text)
    if step and step[1]:
        number = director.rank(text)[0]
        peers = [p for p in order if director.rank(segments[p]) == (number, False)]
        if not peers:
            return ("supplement", [], f"原文以「{step[0]}」开头，整段保留。",
                    "入选段落中未找到同一步的主句。")
        reason = f"「{step[0]}」让 B1 将这段与主句分开保留。"
        if len(peers) == 1:
            peer = peers[0]
            detail = text[step.end():].strip("，。！？、,.! \t")
            if detail and detail not in segments[peer]:
                reason += f"同一步的 {peer} 没有「{detail}」这段原话。"
        return "supplement", peers, reason, "文字不同不能证明信息一定独有。"
    alternatives = [p for p, why in reasons.items() if why == "similar_to:" + key]
    if alternatives:
        return ("first_match", alternatives, "同一步有相似表达，保留输入中先出现的版本。",
                "输入顺序不代表录制先后或质量。")
    pos = order.index(key)
    if pos and re.search(r"保留强调|保留重复强调|强调要保留", brief):
        previous = order[pos - 1]
        for cue in NEGATIVE.findall(text):
            if cue in NEGATIVE.findall(segments[previous]):
                return ("possible_emphasis", [previous],
                        f"与上一段 {previous} 都有「{cue}」。本期要求含「强调」，B1 跳过重复删减。",
                        "可能是强调，不能从文字确认语气，也不能断定只因该指令才保留。")
    negative = NEGATIVE.search(text)
    if negative:
        return "whole", [], f"原句未被排除或暂停，「{negative[1]}」随整段保留。", "未验证否定的语义范围。"
    return "whole", [], "未触发排除或待审规则，保留整段。", ""


def disputed(key, group, segments):
    texts = [segments[p] for p in group]
    if len({director.NUMBER.sub("#", t) for t in texts}) == 1:
        reason = "替换数字后句式相同，原文写法不同，可能存在数值冲突。"
    else:
        reason = "B1 归一化后将不同原句归为一组，可能存在观点冲突。"
    return ("conflict", [p for p in group if p != key], reason,
            "需核对指代和事实。暂停整组，不自动选择或删除。")


def explain(row, decision):
    segments, brief, digest = row
    case, metadata = decision["id"], decision["metadata"]
    order, drop, review = (decision[k] for k in ("order", "drop", "review"))
    records = []

    def add(key, action, explanation):
        rule, related, reason, limit = explanation
        records.append(dict(ref=source_ref(case, digest, key, segments[key]),
                            text=segments[key], action=action, rule=rule,
                            related=related, reason=reason, limit=limit))

    for key in order:
        add(key, "keep", kept(key, segments, brief, order, metadata["dropReasons"]))
    for key in drop:
        add(key, "drop", dropped(key, segments[key], metadata, segments))
    for group in review:
        for key in group:
            add(key, "review", disputed(key, group, segments))
    return dict(id=case, method="B1", directorSha256=B1_SHA256, inputDigest=digest,
                brief=brief, status="needsReview" if review else "recorded",
                order=order, drop=drop, review=review, records=records)


def reports(rows, keys, decisions=None):
    if hashlib.sha256(Path(director.__file__).read_bytes()).hexdigest() != B1_SHA256:
        raise ValueError("directorMismatch")
    keys = keys or list(rows)
    if not keys or len(set(keys)) != len(keys) or not set(keys) <= rows.keys():
        raise ValueError("invalidSelection")
    candidates, _ = director.project(rows, "B1")
    baseline = {item["id"]: item for item in candidates}
    if decisions is not None:
        seen = set()
        for item in decisions:
            key = item["id"]
            if key in seen or key not in baseline:
                raise ValueError("duplicateOrUnknownDecision")
            seen.add(key)
            if item["metadata"]["inputDigest"] != rows[key][2]:
                raise ValueError("staleInput")
            if json.dumps(item, sort_keys=True) != json.dumps(baseline[key], sort_keys=True):
                raise ValueError("decisionMismatch")
        if not set(keys) <= seen:
            raise ValueError("missingDecision")
    return [explain(rows[key], baseline[key]) for key in keys]


def display(report):
    names = {"keep": "保留", "drop": "舍弃", "review": "待核"}
    lines = [f"{report['id']} · B1 · 本期要求　{report['brief']}",
             "输入摘要 " + report["inputDigest"],
             "保留顺序 " + (" → ".join(report["order"]) or "无")]
    for group in report["review"]:
        lines.append("暂停自动选边，请核对这一组原话 " + " / ".join(group))
    for r in report["records"]:
        related = "（关联 " + "、".join(r["related"]) + "）" if r["related"] else ""
        lines.append(f"{names[r['action']]} {r['ref']['segmentId']}{related}　{r['text']}")
        lines.append("  规则判断　" + r["reason"])
        if r["limit"]:
            lines.append("  证据局限　" + r["limit"])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ids", nargs="*")
    parser.add_argument("--decisions", type=Path, help="optional saved B1.jsonl")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--lookup", action="store_true", help="read one source reference on stdin")
    args = parser.parse_args()
    try:
        rows = director.read_inputs(director.INPUT)
        if args.lookup:
            if args.ids or args.decisions or args.json:
                parser.error("--lookup takes only a reference on stdin")
            ref = load_json(sys.stdin.buffer.read().decode("utf8"))
            original = dict(ref=ref, text=resolve_ref(rows, ref))
            sys.stdout.buffer.write((json.dumps(original, ensure_ascii=False) + "\n").encode())
            return 0
        saved = None
        if args.decisions:
            saved = map(load_json, args.decisions.read_text(encoding="utf8").splitlines())
        result = reports(rows, args.ids, saved)
    except (KeyError, TypeError, OSError, ValueError) as exc:
        parser.error(str(exc))
    output = (json.dumps(result, ensure_ascii=False, indent=2) if args.json
              else "\n\n".join(map(display, result)))
    sys.stdout.buffer.write((output + "\n").encode("utf8"))
    return 3 if any(r["review"] for r in result) else 0


if __name__ == "__main__":
    sys.exit(main())
