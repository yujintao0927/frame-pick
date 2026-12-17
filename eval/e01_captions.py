"""Independent checks of E01 simulated captions and the fixed PDF history."""
import argparse
import csv
import hashlib
import json
import subprocess
from pathlib import Path

import e01_check as qc
from e01_check import load, require


def interval(clip, words, ref):
    require(clip["id"] == ref["clipId"], "wrong clip instance")
    ids = ref["wordIds"]
    selected = [w for w in words if w["transcriptRef"] == ref["transcriptRef"] and w["id"] in ids]
    require(ids and [w["id"] for w in selected] == ids, "stale or unordered words")
    start, end = selected[0]["begin"], selected[-1]["end"]
    if start < clip["inUs"] or end > clip["outUs"]:
        return None
    return [(clip["startUs"] + t - clip["inUs"] + 39999) // 40000 for t in (start, end)]


def edit(fixture, step, actual):
    for name in ("key", "head", "status"):
        require(actual[name] == step[name], "edit " + name)
    same(actual["body"], fixture[step["body"]], "edit command")
    response = actual["response"]
    if "receipt" in step:
        same(response, fixture[step["receipt"]], "replay receipt")
    else:
        require(response["code"] == step["code"]
                and response.get("currentRevision") == step.get("currentRevision"), "conflict")


def same(actual, expected, name):
    require(json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True), name)


def audio(path, revision):
    result = qc.decode(path, revision)
    pcm = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-xerror",
                                   "-protocol_whitelist", "file", "-i", str(path), "-vn",
                                   "-f", "f32le", "-"], timeout=45)
    require(len(pcm) == 4 * result["samples"], "PCM size")
    return hashlib.sha256(pcm).hexdigest()


def projection(project, captions, mode, media):
    clips = {clip["id"]: clip for clip in project["clips"]}
    visible = {}
    for ref in captions["references"]:
        group = captions
        if mode == "cross" and ref["clipId"] == "a":
            group = captions["cross"]
            ref = next(r for r in group["references"] if r["id"] == ref["id"])
        if mode == "corrected" and ref["id"] == "pdf":
            ref = captions["corrected"]["reference"]
        frames = interval(clips[ref["clipId"]], group["words"], ref)
        if frames:
            visible[ref["id"]] = (frames, ref)
    plan = media["plan"]["visible"]
    require(len(plan) == len(visible), "visible captions")
    for cue in plan:
        frames, ref = visible[cue["id"]]
        same({k: cue[k] for k in ref}, ref, "media reference")
        require(frames == cue["frames"] and "".join(cue["lines"]) == cue["displayText"], "media cue")
    shared = captions["plans"].get(project["revision"] + "-" + mode)
    if shared:
        for name in ("orphanIds", "cutWords"):
            same(media["plan"][name], shared[name], name)
        for word in shared["wordProjections"]:
            require(word in media["plan"]["wordProjections"], "word projection")
        for item in shared["visible"]:
            cue = next(c for c in plan if c["id"] == item["id"])
            same({k: cue[k] for k in item}, item, "shared time projection")
    expected = {k: v[0] for k, v in visible.items()}
    for stage in ("preview", "export"):
        same(media[stage]["observedFrames"], expected, stage + " pixel intervals")
    return {cue["id"]: cue for cue in plan}


def preview(contracts, media, folders):
    e01, captions = load(contracts / "e01.json"), load(contracts / "captions.json")
    for rev, project, count in (("r1", e01["project"], 29), ("r2", e01["editedProject"], 36)):
        qc.project(project, rev)
        baseline = media["baselines"][rev]
        plans = {}
        for mode in (["regular", "cross", "corrected"] if rev == "r2" else ["regular", "cross"]):
            case = media["cases"][rev + "-" + mode]
            plans[mode] = projection(project, captions, mode, case)
            for stage in ("preview", "export"):
                require(case[stage]["pcmSHA256"] == baseline["pcmSHA256"], "media PCM")
        expected = qc.expected(rev)
        for folder in folders:
            record = load(folder / (rev + "-captions.json"))
            require(record["revision"] == rev and record["extraRequests"] == 0
                    and record["correctionUndone"] is (rev == "r2"), "preview state")
            require(record["pcm"] == baseline["pcmSHA256"], "browser PCM")
            require(len(record["frames"]) == count, "frame probes")
            a = "".join(cue["displayText"] for cue in plans["cross"].values() if cue["clipId"] == "a")
            require(record["transcript"].endswith(" " + a), "deleted words in transcript")
            start, end = plans["regular"]["pdf"]["frames"]
            require(start <= record["playingFrame"] < end, "continuous playback")
            tested = {(row["cross"], row["f"]) for row in record["frames"]}
            require(all((False, f) in tested for f in (start-1, start, end-1, end)), "PDF boundaries")
            if rev == "r2":
                require(all((True, f) in tested for f in range(4)), "cut boundaries")
            for index, row in enumerate(record["frames"]):
                f = row["f"]
                require(0 <= f < len(expected) and expected[f] == (row["source"], row["number"]),
                        "source frame")
                mode = "cross" if row["cross"] else "regular"
                # c9b1181 probes the last six positions after applying the PDF correction.
                if rev == "r2" and index >= count - 6:
                    mode = "corrected"
                matches = [cue for cue in plans[mode].values() if cue["frames"][0] <= f < cue["frames"][1]]
                want = [(cue["id"], "\n".join(cue["lines"])) for cue in matches] or [(None, "")]
                require(want == [(row["actual"], row["text"])], f"{rev} cue at {f}")
            path = folder / (rev + ".mp4")
            if path.exists():
                require(qc.sha(path) == baseline["sha256"] and audio(path, rev) == record["pcm"],
                        "browser download")
            print(rev, count, "positions, playback", record["playingFrame"], "MP4", path.exists())


def history(contracts, folder):
    fixture = load(contracts / "caption-history.json")
    e01, captions = load(contracts / "e01.json"), load(contracts / "captions.json")
    actual = load(folder / "caption-history.json")
    same(fixture["save"], captions["correction"], "correction")
    original = next(r for r in captions["references"] if r["id"] == "pdf")
    snapshots = dict(r1=e01["project"], r2=e01["editedProject"])
    for rev, ref in (("r3", captions["corrected"]["reference"]), ("r4", original)):
        snapshots[rev] = dict(snapshots["r2"], revision=rev, caption=ref)
        same(fixture[rev], snapshots[rev], "fixture snapshot")
    same(actual["snapshots"], snapshots, "immutable snapshots")
    for step, observed in zip(fixture["edits"], actual["edits"], strict=True):
        edit(fixture, step, observed)
    same(actual["exports"], fixture["exports"], "unsupported export")
    pcm = audio(folder / "r2.mp4", "r2")
    require(pcm == captions["pcmSHA256"]["r2-regular"], "r2 audio")
    same(actual["r2PcmByHead"], dict.fromkeys(("r2", "r3", "r4"), pcm), "fixed asset")
    data = (folder / "counts.csv").read_bytes()
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    rows = list(csv.DictReader(data.decode(encoding).splitlines()))
    require(sorted(r["revision"] for r in rows) == ["r1", "r2"], "unexpected exports")
    for row in rows:
        rev = row["revision"]
        job = load(folder / (rev + ".json"))["job"]
        qc.download(job, rev, qc.sha(folder / (rev + ".mp4")))
        require(row["job_id"] == job["jobId"] and row["state"] == "succeeded"
                and all(row[k] == "1" for k in ("registered", "hashes", "receipts")), "counts")
    print("Four snapshots, eight edits, two refused exports, two original artifacts verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contracts", type=Path)
    parser.add_argument("--media", type=Path)
    parser.add_argument("--preview", nargs="+", type=Path)
    parser.add_argument("--history", nargs="+", type=Path)
    args = parser.parse_args()
    if bool(args.preview) != bool(args.media) or not (args.preview or args.history):
        parser.error("supply --preview with --media, or --history")
    if args.preview:
        preview(args.contracts, load(args.media), args.preview)
    for folder in args.history or []:
        history(args.contracts, folder)
