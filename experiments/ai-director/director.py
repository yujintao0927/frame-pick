"""Whole-segment experiments. Reads inputs only. Never runs a scorer."""
import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

INPUT = Path(__file__).resolve().parents[2] / "eval/inputs.jsonl"
NUMBER = re.compile(r"[零〇一二两三四五六七八九十百千万亿\d]+(?:[点.]\d+)?")
STEP = re.compile(r"^(补充)?第([一二三四五六七八九十]|\d+)步")
MARK = re.compile(r"^(?:试音[，。]|重新开始[。！]?$)|(?:这句说反了|等我一下|重新来|这段作废)[。！]?$")
GUARD = re.compile(r"不|没|无|别|未|只|要是|若|如果|除非|才|可能|说|认为|建议|补充|强调|再重复|[“”]")
FIX = re.compile(r"^刚才(?:的)?数字说错了[，,](?:实际|正确)(?:上)?是(.+)$")


def clean(text):
    return re.sub(r"[，。！？、…\s,.!?]", "", text)


def rank(text):
    match = STEP.match(text)
    if match:
        n = match[2]
        return (int(n) if n.isdigit() else "一二三四五六七八九十".index(n)+1, bool(match[1]))
    if text.startswith(("最后", "总之", "总结")):
        return (float("inf"), False)
    return (0, False)


def duplicate(a, b):
    # Keep scope-sensitive clauses even when they share a high character overlap.
    if not STEP.match(a) or rank(a) != rank(b) or GUARD.search(a+b):
        return False
    x, y = clean(STEP.sub("", a)), clean(STEP.sub("", b))
    if min(len(x), len(y)) < 6 or NUMBER.search(x+y):
        return False
    if x == y:
        return True
    # Compare verb-first instructions with 把 constructions. Require matching
    # objects after narrow normalization, never rely on character overlap alone.
    for direct, ba in ((x, y), (y, x)):
        ba = re.sub("清楚$", "清", ba)
        if not ba.startswith("把") or not ba.endswith(direct[:2]):
            continue
        obj = re.sub("了什么$", "的事情", direct[2:])
        if len(obj) >= 4 and obj == ba[1:-2]:
            return True
    return False


def rules(segments, brief):
    deleted = {k: "restart" for k, t in segments.items()
               if MARK.search(t) and not re.search(r"引用|有人说|比如|例如|[“”「」：]", t)}
    groups = defaultdict(list)
    for k, t in segments.items():
        if k in deleted:
            continue
        claim = re.sub(r"^我不(?=支持|赞成|建议|同意)", "我", t)
        step = STEP.match(t)
        if step:
            claim = step[0] + NUMBER.sub("#", t[step.end():])
        elif NUMBER.search(t):
            claim = NUMBER.sub("#", claim)
        groups[claim].append(k)
    review = [ids for ids in groups.values()
              if len({segments[i] for i in ids}) > 1]
    paused = {i for group in review for i in group}

    # A correction must have one unambiguous antecedent and matching unit.
    ids = list(segments)
    if len(ids) == 2 and not paused and not deleted:
        old, new = ids
        fix = FIX.fullmatch(segments[new])
        if fix and re.fullmatch(r"(?:一共|总共|合计)是.+", segments[old]):
            value = re.sub(r"^(?:一共|总共|合计)是", "", segments[old])
            if (NUMBER.match(value) and NUMBER.match(fix[1])
                    and NUMBER.sub("#", value) == NUMBER.sub("#", fix[1])):
                deleted[old] = "corrected_by:" + new

    active = [k for k in segments if k not in deleted and k not in paused]
    for i, j in combinations(active, 2):
        if i in deleted or j in deleted:
            continue
        a, b = segments[i], segments[j]
        for short, long in ((i, j), (j, i)):
            s, t = segments[short], segments[long]
            if (s.endswith(("……", "...")) and len(clean(s)) >= 4 and not GUARD.search(s)
                    and not NUMBER.search(STEP.sub("", s))
                    and clean(t).startswith(clean(s)) and len(clean(t)) > len(clean(s))
                    and not t.endswith(("……", "...")) and "强调" not in brief):
                deleted[short] = "completed_by:" + long
                break
        else:
            if "强调" not in brief and duplicate(a, b):
                deleted[j] = "similar_to:" + i
    order = [k for k in active if k not in deleted]
    if re.search(r"原顺序|上传顺序|不要重排|只删", brief):
        return dict(order=order, drop=list(deleted), review=review), deleted
    if "顺序" in brief and all(rank(segments[k])[0] or segments[k].endswith("？") for k in order):
        order.sort(key=lambda k: rank(segments[k]))
    elif "开头" in brief and "结尾" in brief:
        def position(k):
            if re.match(r"^(今天分享|有.+[点条个]建议|大家好)", segments[k]):
                return -1
            return int(bool(re.match(r"^(就讲到这里|感谢观看|下期再见)", segments[k])))
        order.sort(key=position)
    elif re.search(r"先过去再现在|从早到晚|按时间正序", brief):
        years = ("前年", "去年", "今年", "明年")
        if all(segments[k].startswith(years) for k in order):
            order.sort(key=lambda k: years.index(segments[k][:2]))
    return dict(order=order, drop=list(deleted), review=review), deleted


def validate(plan, segments):
    if type(plan) is not dict or set(plan) != {"order", "drop", "review"}:
        raise ValueError("unexpected fields")
    if any(type(v) is not list for v in plan.values()):
        raise ValueError("expected arrays")
    ids = plan["order"] + plan["drop"]
    for group in plan["review"]:
        if type(group) is not list or not group:
            raise ValueError("invalid review group")
        ids.extend(group)
    if any(type(k) is not str for k in ids) or Counter(ids) != Counter(segments.keys()):
        raise ValueError("unknown, duplicate or missing segment")


def read_inputs(path):
    rows = {}
    for line in path.read_text(encoding="utf8").splitlines():
        row = json.loads(line, object_pairs_hook=unique_object)
        pairs = row["segments"]
        if (not isinstance(row["id"], str) or not row["id"].strip() or row["id"] in rows
                or not isinstance(pairs, list) or not pairs or not isinstance(row["brief"], str)
                or not all(isinstance(p, list) and len(p) == 2 and
                           all(isinstance(x, str) and x.strip() for x in p) for p in pairs)
                or len(dict(pairs)) != len(pairs)):
            raise ValueError("invalid or duplicate input")
        rows[row["id"]] = (dict(pairs), row["brief"], hashlib.sha256(line.encode()).hexdigest())
    return rows


def decode_ranked(values, segments):
    if not isinstance(values, dict) or values.keys() != segments.keys():
        raise ValueError("wrong rank keys")
    order, drop, groups = {}, [], defaultdict(list)
    for key, rank_value in values.items():
        if type(rank_value) is not int or abs(rank_value) > len(segments):
            raise ValueError("invalid rank")
        if rank_value > 0:
            if rank_value in order:
                raise ValueError("tied rank")
            order[rank_value] = key
        elif rank_value < 0:
            groups[rank_value].append(key)
        else:
            drop.append(key)
    return dict(order=[order[i] for i in sorted(order)], drop=drop, review=list(groups.values()))


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def project(rows, method, raw=None):
    records = {}
    if raw:
        for line in raw.read_text(encoding="utf8").splitlines():
            r = json.loads(line, object_pairs_hook=unique_object)
            if r["id"] in records or r["id"] not in rows:
                raise ValueError("duplicate or unknown response")
            records[r["id"]] = r
    predictions, errors = [], []
    for key, (segments, brief, digest) in rows.items():
        reasons = {}
        if method == "B0":
            plan = dict(order=list(segments), drop=[], review=[])
        elif method == "B1":
            plan, reasons = rules(segments, brief)
        else:
            try:
                record = records[key]
                if record["digest"] != digest or record["finish"] != "stop":
                    raise ValueError("stale or incomplete response")
                plan = json.loads(record["response"], object_pairs_hook=unique_object)
                if record.get("encoding") == "ranked":
                    plan = decode_ranked(plan, segments)
                validate(plan, segments)
            except (ValueError, TypeError, KeyError) as error:
                errors.append(dict(id=key, error=str(error)))
                continue  # Missing rows count as failures. Never substitute B1.
        validate(plan, segments)
        metadata = dict(method=method, inputDigest=digest, dropReasons=reasons)
        if method == "B1":
            metadata["similarity"] = {}
            for k, reason in reasons.items():
                if reason.startswith(("similar_to:", "completed_by:")):
                    ref = reason.split(":", 1)[1]
                    a, b = clean(segments[k]), clean(segments[ref])
                    shared = sum((Counter(a) & Counter(b)).values())
                    metadata["similarity"][k] = round(2*shared / (len(a)+len(b)), 3)
        predictions.append(dict(id=key, **plan, metadata=metadata))
    return predictions, errors


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--inputs", type=Path, default=INPUT)
    parser.add_argument("--raw", type=Path)
    args = parser.parse_args()
    rows = read_inputs(args.inputs)
    args.out.mkdir(parents=True, exist_ok=False)
    for method in (["B0", "B1", "C1"] if args.raw else ["B0", "B1"]):
        predictions, errors = project(rows, method, args.raw if method == "C1" else None)
        with (args.out / (method + ".jsonl")).open("x", encoding="utf8") as out:
            for row in predictions:
                print(json.dumps(row, ensure_ascii=False), file=out)
        print(method, len(predictions), "valid,", len(errors), "rejected")
        if errors:
            (args.out / "rejected.json").write_text(json.dumps(errors, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
