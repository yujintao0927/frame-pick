"""M1 fixture checks only. No application dependencies."""
import json
import re
from copy import deepcopy
from fractions import Fraction
from math import ceil
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def require(ok, code):
    if not ok:
        raise ValueError(code)


def check_time(t):
    if "next" in t:
        current = t.copy()
        following = current.pop("next")
        require(current["sourceUs"][1] == following["sourceUs"][0], "RANGE")
        check_time(current | following)
    lo, hi = t["sourceUs"]
    points = t["projectUs"]
    require(all(a < b for a, b in zip(points, points[1:])) and lo < hi, "RANGE")
    streams = [t["audio"], t["video"]]
    origin = min(int(s["firstPts"]) * Fraction(*s["timeBase"]) for s in streams)
    require(origin == Fraction(*t["origin"]), "ORIGIN")
    tb = Fraction(*t["video"]["timeBase"])
    ticks = [ceil((origin + Fraction(x, 10**6)) / tb) for x in (lo, hi)]
    require(list(map(str, ticks)) == t["ticks"], "TICKS")
    selected = [p for p in t["video"]["pts"] if lo <= (int(p)*tb - origin)*10**6 < hi]
    require(selected and selected == t["selected"], "PTS")
    for rate, key in [(Fraction(*t["fps"]), "frameCounts"), (Fraction(t["sampleRate"]), "sampleCounts")]:
        bounds = [ceil(x * rate / 10**6) for x in points]
        require([b-a for a, b in zip(bounds, bounds[1:])] == t[key], "OUTPUT")


def check_edit(e):
    p, req, r = e["project"], e["request"], e["receipt"]
    a, b = p["clips"]
    cmd, = req["commands"]
    anchor = p["overlays"][0]["anchor"]
    require(p["timeUnit"] == "us", "UNIT")
    require(req["baseRevision"] == p["revision"], "BASE")
    require(cmd["op"] == "rippleDelete" and cmd["clipId"] == a["id"]
            and cmd["fromSourceUs"] == a["inUs"] < cmd["toSourceUs"] < a["outUs"], "RANGE")
    require(anchor["clipId"] == b["id"] and b["inUs"] <= anchor["sourceUs"] < b["outUs"], "ANCHOR")
    before, after = [[start + x - b["inUs"] for x in (b["outUs"], anchor["sourceUs"])]
                     for start in (b["startUs"], a["outUs"] - cmd["toSourceUs"])]
    require([before, after] == [e["before"], e["after"]], "POSITION")
    require(r == dict(projectId=p["projectId"], revision="r2", parentId=p["revision"],
                      groupId=req["groupId"], clipMap={c["id"]: [c["id"]] for c in (a, b)},
                      orphanIds=[], invalidated=dict(oldUs=[[0, before[0]]], newUs=[[0, after[0]]]),
                      preview=dict(revision="r2", state="pending")), "RECEIPT")
    conflict = e["conflict"]
    require(conflict["currentRevision"] == r["revision"] and conflict["code"] == "REVISION_CONFLICT"
            and conflict["conflictIds"] == [a["id"]] and conflict["retryable"] is False, "CONFLICT")


def check_import(i):
    c, old, bad = i["complete"], i["unavailable"], i["invalid"]
    require(c == dict(status=202, body=dict(uploadId=bad["uploadId"], state="uploaded",
                                           jobId=bad["jobId"])), "COMPLETE")
    for j, code, retry in [(bad, "INVALID_MEDIA", False), (old, "PROBE_UNAVAILABLE", True)]:
        error = j["error"]
        require(j["state"] == "failed" and j["stage"] == "probe" and j["uploadState"] == "probe_failed"
                and "assetId" not in j and error["code"] == code and error["retryable"] is retry
                and error["requestId"] and error["message"], "FAILURE")
    for j in (i["ready"], i["recovered"]):
        require(j["state"] == "succeeded" and j["stage"] == "probe" and j["uploadState"] == "ready"
                and isinstance(j.get("assetId"), str) and j["assetId"] and "error" not in j, "READY")
    latest, new = i["latest"], i["recovered"]
    require(i["retry"]["status"] == 202 and old["jobId"] != latest["jobId"]
            and latest["jobId"] == i["retry"]["body"]["jobId"] == new["jobId"]
            and latest["uploadId"] == old["uploadId"] == new["uploadId"], "RETRY")
    accepted, seq = [], -1
    for index, event in enumerate(i["events"]):
        if event["jobId"] == latest["jobId"] and event["seq"] > seq:
            accepted.append(index)
            seq = event["seq"]
    require(accepted == i["accepted"] and seq == new["seq"], "EVENTS")


def check_verification(imports, v):
    for name in ("pending", "running", "succeeded", "failed", "replacement"):
        body = v[name]
        source = imports["recovered" if name == "replacement" else "ready"]
        state = "succeeded" if name == "replacement" else name
        require(body.get("assetId") == source["assetId"] and body.get("stage") == "verify"
                and body.get("state") == state and body.get("usable") is (state == "succeeded"), "VERIFY")
        if state == "failed":
            error = body.get("error")
            require(isinstance(error, dict) and error.get("code") == "DECODE_FAILED"
                    and error.get("retryable") is False and error.get("message") and error.get("requestId"), "VERIFY")
        else:
            require("error" not in body, "VERIFY")

    for case in v["scenarios"]:
        current = imports[case["current"]]["assetId"]
        allowed = [False]
        for event in case["events"]:
            body = v[event]
            if body["assetId"] != current:
                allowed.append(allowed[-1])
            else:
                allowed.append(body["stage"] == "verify" and body["state"] == "succeeded"
                               and body["usable"] is True and "error" not in body)
        require(all(type(x) is bool for x in case["allowed"]) and case["allowed"] == allowed, "GATE")


def validate(data):
    def visit(obj, key=""):
        if isinstance(obj, dict):
            for name, value in obj.items():
                visit(value, name)
        elif isinstance(obj, list):
            for value in obj:
                visit(value, key)
        elif key.endswith("Us"):
            require(type(obj) is int and 0 <= obj < 2**53, "US")
    visit(data)
    check_edit(data["edit"])
    check_time(data["time"])
    check_import(data["import"])
    check_verification(data["import"], data["verification"])


def run(base, rejects, checker):
    cases = json.loads((ROOT / rejects).read_text(encoding="utf8"))
    checker(base)
    for path, value, reason in cases:
        data = deepcopy(base)
        target = data
        *parents, field = path.split(".")
        for key in parents:
            target = target[int(key) if key.isdigit() else key]
        target[int(field) if field.isdigit() else field] = value
        try:
            checker(data)
        except ValueError as exc:
            require(str(exc) == reason, f"{path}: {exc} != {reason}")
        else:
            raise AssertionError(path)
    print(f"Python: {rejects} positive accepted, {len(cases)} rejected as expected")


if __name__ == "__main__":
    from e01_checks import check_e01
    from recovery_checks import check_recovery
    from caption_checks import check_captions
    from caption_history_checks import check_caption_history
    from caption_trial_checks import check_caption_trial

    base = json.loads((ROOT / "m1.json").read_text(encoding="utf8"))
    doc = (ROOT.parent / "docs/07-backend.md").read_text(encoding="utf8")
    examples = [json.loads(x) for x in re.findall(r"```json\s*(.*?)```", doc, re.S)]
    require(all(base["edit"][k] in examples for k in ("project", "request")), "07 drift")
    run(base, "reject.json", validate)
    e01 = json.loads((ROOT / "e01.json").read_text(encoding="utf8"))
    run(e01, "e01-reject.json", check_e01)
    recovery = json.loads((ROOT / "recovery.json").read_text(encoding="utf8"))
    run(recovery, "recovery-reject.json", lambda trace: check_recovery(trace, e01))
    captions = json.loads((ROOT / "captions.json").read_text(encoding="utf8"))
    run(captions, "captions-reject.json", lambda sample: check_captions(sample, e01))
    history = json.loads((ROOT / "caption-history.json").read_text(encoding="utf8"))
    # Include the read-only inputs in each negative case's deep copy.
    run(dict(history, e01=e01, captions=captions), "caption-history-reject.json",
        lambda data: check_caption_history(data, data["e01"], data["captions"]))
    trial = json.loads((ROOT / "caption-trial.json").read_text(encoding="utf8"))
    run(trial, "caption-trial-reject.json", lambda data: check_caption_trial(data, e01, captions, history))
