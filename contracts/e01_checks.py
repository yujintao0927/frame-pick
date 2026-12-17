"""Synthetic E01 only. Derive the two snapshots and compare ordered worker projections."""
from hashlib import sha256
from json import dumps, loads
from pathlib import Path


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def same(actual, expected, reason):
    # JSON distinguishes true from 1, unlike Python equality.
    require(dumps(actual, sort_keys=True) == dumps(expected, sort_keys=True), reason)


def digest(name):
    return sha256(name.encode()).hexdigest()


def check_e01(data):
    order = list("ajgdhi")
    d = data["decision"]
    lines = (Path(__file__).resolve().parents[1] / "eval/inputs.jsonl").read_text(encoding="utf8").splitlines()
    source, = [line for line in lines if loads(line)["id"] == "E01"]
    require(d["metadata"]["inputDigest"] == digest(source), "B1")
    require(d["id"] == "E01" and d["order"] == order and d["drop"] == list("cbef")
            and d["review"] == [] and d["metadata"]["method"] == "B1", "B1")
    clips = [dict(id=k, assetId=k, inUs=0, outUs=2000000, startUs=i*2000000)
             for i, k in enumerate(order)]
    project = dict(schemaVersion=1, projectId="synthetic-E01", revision="r1",
                   timeUnit="us", clips=clips, overlays=[])
    same(data["project"], project, "PROJECT")
    bindings = {b["sourceId"]: b for b in data["bindings"]}
    imports = {b["assetId"]: b for b in data["imports"]}
    require(len(data["bindings"]) == len(data["imports"]) == len(imports) == 10
            and set(bindings) == set("abcdefghij")
            and len({b["assetId"] for b in bindings.values()}) == 10, "BINDING")
    for k, b in bindings.items():
        require(b["assetId"] and b["digestRef"] == digest(k), "BINDING")
        same(imports.get(b["assetId"]), dict(b, durationUs=2000000), "BINDING")
    ids = [bindings[k]["assetId"] for k in order]
    same(data["resolvedClips"], [dict(c, assetId=a) for c, a in zip(clips, ids)], "RESOLVE")
    edit = data["edit"]
    same(edit, dict(groupId="e01-cut", baseRevision=project["revision"], commands=[
        dict(op="rippleDelete", clipId="a", fromSourceUs=0, toSourceUs=1000000)]), "EDIT")
    clips[0]["inUs"] = edit["commands"][0]["toSourceUs"]
    duration = 0
    for clip in clips:
        clip["startUs"] = duration
        duration += clip["outUs"] - clip["inUs"]
    same(data["editedProject"], dict(project, revision="r2"), "REVISION")
    same(data["receipt"], dict(projectId=project["projectId"], revision="r2", parentId="r1",
         groupId=edit["groupId"], clipMap={k: [k] for k in order}, orphanIds=[],
         invalidated=dict(oldUs=[[0, 12000000]], newUs=[[0, duration]]),
         preview=dict(revision="r2", state="pending")), "RECEIPT")

    current = {s["assetId"]: s for s in data["current"]}
    require(len(data["current"]) == len(ids) and set(current) == set(ids)
            and [s["assetId"] for s in data["saved"]] == ids, "REFERENCES")
    for s in data["saved"]:
        a = s["assetId"]
        require(all(type(s[k]) is int and 0 < s[k] < 2**53
                    for k in ("permissionVersion", "verificationEpoch")), "ACCESS")
        same(current[a], dict(s, canRead=True, canRender=True, verification=dict(
             assetId=a, stage="verify", state="succeeded", usable=True)), "ACCESS")

    render = data["render"]
    base = dict(protocol=1, jobId="job2", epoch=3, attempt=2, revision="r2", planId="plan2",
                profileRef="synthetic-180p25", limits=dict(timeoutSec=30, outputBytes=10000000))
    same(render, dict(base, stage="render", inputs=render["inputs"]), "REQUEST")
    require(len(render["inputs"]) == len(ids), "INPUTS")
    for i, (item, a, clip) in enumerate(zip(render["inputs"], ids, clips)):
        expected = dict(assetId=a, ref=f"in{i}.mov", digestRef=imports[a]["digestRef"])
        if clip["inUs"] or "inUs" in item or "outUs" in item:
            expected.update(inUs=clip["inUs"], outUs=clip["outUs"])
        same(item, expected, "INPUTS")

    result = dict(type="result", jobId=base["jobId"], epoch=base["epoch"],
                  engineVersion="synthetic-2", warnings=[], durationUs=duration, digestRef=digest("rendered"))
    same(data["renderResult"], dict(result, stage="render", assetIds=ids, outputRef="video.mp4"), "RESULT")
    same(data["verify"], dict(base, stage="verify", durationUs=duration, inputs=[
        dict(assetId="rendered", ref="video.mp4", digestRef=result["digestRef"])]), "VERIFY_REQUEST")
    same(data["verifyResult"], dict(result, stage="verify", assetIds=["rendered"],
         frames=duration*25//1000000, samples=duration*48000//1000000), "VERIFY_RESULT")

    view = data["view"]
    require(view["revision"] == base["revision"] and view["jobId"] == base["jobId"], "STALE")
    seq, accepted = view["seq"], []
    for i, event in enumerate(data["events"]):
        if (event["revision"] == view["revision"] and event["jobId"] == view["jobId"]
                and type(event["seq"]) is int and seq < event["seq"] < 2**53):
            accepted.append(i)
            seq = event["seq"]
    same(data["accepted"], accepted, "STALE")
    for item in data["artifacts"]:
        same(item["display"], view["revision"] == item["requested"] == item["actual"], "ARTIFACT")
