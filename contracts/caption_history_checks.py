"""Replay one mock-h correction and its immediate inverse against immutable E01 snapshots."""
from e01_checks import require, same


def replay(data, e01, pdf):
    snapshots = {p["revision"]: p for p in (e01["project"], e01["editedProject"])}
    head = e01["editedProject"]["revision"]
    ledger = {}
    attempts = [("save-pdf", "save"), ("save-pdf", "save"), ("save-pdf", "undo"), ("tab-b", "save"),
                ("undo-pdf", "undo"), ("undo-pdf", "undo"), ("save-pdf", "save"), ("tab-c", "undo")]
    require(len(data["edits"]) == len(attempts), "TRACE")
    for step, (key, operation) in zip(data["edits"], attempts):
        request = data[operation]
        if key in ledger:
            original, result = ledger[key]
            if request != original:
                result = dict(status=409, code="KEY_CONFLICT")
        elif request["baseRevision"] != head:
            result = dict(status=409, code="REVISION_CONFLICT", currentRevision=head)
        else:
            previous = snapshots[head]
            receipt = operation + "Receipt"
            head = data[receipt]["revision"]
            caption = dict(previous.get("caption", pdf), displayText=request["commands"][0]["displayText"])
            snapshots[head] = dict(previous, revision=head, caption=caption)
            result = dict(status=200, receipt=receipt)
            ledger[key] = request, result
        same(step, dict(result, key=key, body=operation, head=head), "TRACE")
    return snapshots, head


def check_caption_history(data, e01, captions):
    base = e01["editedProject"]
    require(data["projectId"] == base["projectId"] == captions["projectId"] and data["simulated"] is True
            and data["reviewOnly"] is True and base["revision"] == "r2" and "caption" not in base, "SCOPE")
    pdf = next(c for c in captions["references"] if c["id"] == "pdf")
    matches = [c for c in base["clips"] if c["id"] == "h"]
    require(len(matches) == 1 and matches[0]["assetId"] == pdf["clipId"] == "h"
            and pdf["transcriptRef"] == "mock-h" and pdf["wordIds"] == ["check", "format", "file", "open"], "ANCHOR")
    clip = matches[0]
    boundary, raw = clip["inUs"], []
    for key in pdf["wordIds"]:
        words = [w for w in captions["words"] if w["transcriptRef"] == pdf["transcriptRef"] and w["id"] == key]
        require(len(words) == 1 and boundary <= words[0]["begin"] < words[0]["end"] <= clip["outUs"], "ANCHOR")
        boundary = words[0]["end"]
        raw.append(words[0]["text"])
    require("".join(raw) == pdf["displayText"], "ANCHOR")

    plan = captions["plans"]["r2-regular"]
    require(pdf["id"] not in plan["orphanIds"] and not set(pdf["wordIds"]).intersection(plan["cutWords"]), "ANCHOR")
    visible = next(c for c in plan["visible"] if c["id"] == pdf["id"])
    spans = [visible["projectUs"]]
    anchor = dict(captionId=pdf["id"], clipId=pdf["clipId"], transcriptRef=pdf["transcriptRef"], wordIds=pdf["wordIds"])
    undo = dict(baseRevision="r3", groupId="undo-mock-pdf",
                commands=[dict(anchor, op="correctCaption", displayText=pdf["displayText"])])
    for name, expected, rev in [("save", captions["correction"], "r3"), ("undo", undo, "r4")]:
        commands = data[name]["commands"]
        require(isinstance(commands, list) and len(commands) == 1, "COMMAND")
        require(isinstance(commands[0], dict) and all(commands[0].get(k) == v for k, v in anchor.items()), "ANCHOR")
        same(data[name], expected, "COMMAND")
        same(data[name + "Receipt"], dict(projectId=base["projectId"], revision=rev,
             parentId=expected["baseRevision"], groupId=expected["groupId"], orphanIds=[],
             clipMap={c["id"]: [c["id"]] for c in base["clips"]}, invalidated=dict(oldUs=spans, newUs=spans),
             preview=dict(revision=rev, state="pending")), "RECEIPT")

    snapshots, head = replay(data, e01, pdf)
    same(data["history"], list(snapshots), "HISTORY")
    for rev in ("r3", "r4"):
        same(data[rev], snapshots[rev], "HISTORY")

    # Resolve each review from its requested snapshot, even after undo.
    renders = []
    for rev in ("r2", "r3", "r4"):
        ref = snapshots[rev].get("caption", pdf)
        case = "r2-regular" if ref == pdf else "r2-corrected"
        renders.append(dict(revision=rev, baseVideoRevision=base["revision"], mediaCase=case,
                            displayText=ref["displayText"], frames=visible["frames"], showOnHead=rev == head))
    same(data["renders"], renders, "RENDER")
    same(data["exports"], [dict(body=dict(kind="export", baseRevision=rev),
         status=422, code="INVALID_EXPORT") for rev in ("r3", "r4")], "EXPORT")
