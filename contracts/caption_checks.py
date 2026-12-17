"""Small E01 test projections, using source microseconds and half-open ranges."""
import re

from e01_checks import require, same


def project_cues(project, words, cues, cross=False):
    clips = {c["id"]: c for c in project["clips"]}
    index = {(w["transcriptRef"], w["id"]): w for w in words}
    require(len(index) == len(words), "WORD")
    for w in words:
        require(type(w["begin"]) is type(w["end"]) is int and 0 <= w["begin"] < w["end"] <= 2000000, "WORD")
    require(len({c["id"] for c in cues}) == len(cues), "ANCHOR")
    visible, orphan, cut, projections = [], [], [], []
    for cue in cues:
        clip = clips.get(cue["clipId"])
        ref = cue["transcriptRef"]
        require(clip is not None, "ANCHOR")
        suffix = "-cross" if cross and clip["assetId"] == "a" else ""
        require(ref == "mock-" + clip["assetId"] + suffix, "ANCHOR")
        group = [index.get((ref, key)) for key in cue["wordIds"]]
        require(group and all(group) and all(a["end"] <= b["begin"] for a, b in zip(group, group[1:])), "ANCHOR")
        require("".join(w["text"] for w in group) == cue["displayText"], "RAW")
        lo, hi = clip["inUs"], clip["outUs"]
        offset = clip["startUs"] - lo
        spans = []
        for w in group:
            a, b = w["begin"], w["end"]
            crossed = a < lo < b or a < hi < b
            if crossed:
                cut.append(w["id"])
            span = [a + offset, min(b, hi) + offset] if lo <= a < hi else None
            spans.append(span)
            projections.append(dict(clipId=clip["id"], transcriptRef=ref, wordId=w["id"],
                                    projectUs=span, cut=crossed))
        if None in spans:
            orphan.append(cue["id"])
            continue
        bounds = [spans[0][0], spans[-1][1]]
        frames = [(us + 39999) // 40000 for us in bounds]
        require(frames[0] < frames[1] and (not visible or visible[-1]["frames"][1] <= frames[0]), "PROJECTION")
        visible.append(dict(id=cue["id"], projectUs=bounds, frames=frames))
    return dict(visible=visible, orphanIds=orphan, cutWords=cut, wordProjections=projections)


def check_captions(sample, e01):
    r1, r2 = e01["project"], e01["editedProject"]
    require(sample["projectId"] == r2["projectId"] and sample["simulated"] is True
            and sample["reviewOnly"] is True, "SCOPE")
    for project, variant in [(r1, "regular"), (r2, "regular"), (r2, "cross")]:
        cross = variant == "cross"
        source = sample["cross"] if cross else sample
        plan = project_cues(project, source["words"], source["references"], cross)
        ids = ("sent", "cv") if cross else ("file",)
        plan["wordProjections"] = [p for p in plan["wordProjections"] if p["wordId"] in ids]
        same(sample["plans"][project["revision"] + "-" + variant], plan, "PROJECTION")

    edit = sample["correction"]
    cue = next(c for c in sample["references"] if c["id"] == "pdf")
    clip = next(c for c in r2["clips"] if c["id"] == cue["clipId"])
    word = next(w for w in sample["words"] if w["transcriptRef"] == cue["transcriptRef"] and w["id"] == "file")
    require(set(edit) == {"baseRevision", "groupId", "commands"}
            and isinstance(edit["groupId"], str) and edit["groupId"].strip()
            and len(edit["commands"]) == 1, "DISPLAY_ONLY")
    cmd = edit["commands"][0]
    anchor = dict(captionId=cue["id"], clipId=clip["id"], transcriptRef=cue["transcriptRef"], wordIds=cue["wordIds"])
    require(edit["baseRevision"] == r2["revision"] and all(cmd.get(k) == v for k, v in anchor.items()), "STALE_CAPTION")
    other = sample["otherInstance"]
    require(other["assetId"] == clip["assetId"] and other["clipId"] != clip["id"]
            and other["acceptsCorrection"] is (other["clipId"] == cmd["clipId"]), "STALE_CAPTION")
    text = cue["displayText"].replace("文牛", "文件")
    require(word["text"] == "文牛" and text != cue["displayText"], "RAW")
    same(cmd, dict(anchor, op="correctCaption", displayText=text), "DISPLAY_ONLY")
    same(sample["corrected"], dict(baseRevision=r2["revision"], reference=dict(cue, displayText=text),
                                   clip=clip, word=word), "DISPLAY_ONLY")
    hashes = sample["pcmSHA256"]
    require(re.fullmatch("[0-9a-f]{64}", hashes["r2-regular"])
            and hashes["r2-regular"] == hashes["r2-corrected"], "AUDIO")
