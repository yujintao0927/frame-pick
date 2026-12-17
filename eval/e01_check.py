"""Independent, offline QC for the locked synthetic E01 r1/r2 pair."""
import argparse
import array
import csv
import hashlib
import json
import re
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

from score import invalid, unique

ORDER = "ajgdhi"
TOTALS = {"r1": (300, 576000, 12000000), "r2": (275, 528000, 11000000)}
T08_CASES = (
    ("baseline", "r1", "succeeded", None, 200, True),
    ("partial", "r1", "failed", "DIGEST_MISMATCH", 404, False),
    ("render_failed", "r1", "failed", "MEDIA_FAILED", 404, False),
    ("exit", "r1", "failed", "MISSING_OR_WRONG_RESULT", 404, False),
    ("exit_after_result", "r1", "failed", "MEDIA_FAILED", 404, False),
    ("failed", "r1", "failed", "MEDIA_FAILED", 404, False),
    ("short", "r1", "failed", "INVALID_VERIFICATION", 404, False),
    ("copy_failure", "r1", "succeeded", None, 200, False),
    ("cut", "r2", "succeeded", None, 200, True),
)
T08_SUCCESS = {"baseline": "r1", "copy_failure": "retry", "cut": "r2"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def parse(text):
    return json.loads(text, object_pairs_hook=unique, parse_constant=invalid)


def load(path):
    return parse(path.read_text(encoding="utf-8-sig"))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def expected(rev):
    require(rev in TOTALS, "revision")
    return [(s, frame) for s in ORDER
            for frame in range(25 if rev == "r2" and s == "a" else 0, 50)]


def counts(rev, frames, samples, duration):
    values = frames, samples, duration
    require(all(type(v) is int for v in values) and values == TOTALS[rev], f"{rev} totals {values}")


def project(p, rev):
    require(p["revision"] == rev, "revision")
    require(p["projectId"] == "synthetic-E01" and p["timeUnit"] == "us"
            and p["schemaVersion"] == 1 and p["overlays"] == [], "project")
    require([c["id"] for c in p["clips"]] == list(ORDER), "order")
    start = 0
    for c in p["clips"]:
        begin = 1000000 if rev == "r2" and c["id"] == "a" else 0
        require(c["assetId"] == c["id"], "logical binding")
        values = c["inUs"], c["outUs"], c["startUs"]
        require(all(type(v) is int for v in values) and values == (begin, 2000000, start),
                "interval " + c["id"])
        start += 2000000 - begin


def compare_frames(rev, frames):
    target = expected(rev)
    require(len(frames) == len(target), "frame count")
    for i, (want, got) in enumerate(zip(target, frames)):
        require(want == got, f"{rev} frame {i}: expected {want}, got {got}")


def registration(saved, current, registered):
    """Check a single attempted registration against the six frozen sources."""
    before = {s["assetId"]: s for s in saved}
    now = {s["assetId"]: s for s in current}
    require(len(saved) == len(before) == 6, "saved sources")
    require(type(registered) is int and registered in (0, 1), "registration count")
    allowed = len(current) == 6 and now.keys() == before.keys()
    for key, old in before.items():
        row = now.get(key, {})
        for field in ("sourceId", "durationUs", "digestRef"):
            if field in old:
                allowed &= row.get(field) == old[field]
        for field in ("permissionVersion", "verificationEpoch"):
            allowed &= (type(old[field]) is int and old[field] > 0
                        and type(row.get(field)) is int and row[field] == old[field])
        v = row.get("verification") or {}
        allowed &= (row.get("canRead") is True and row.get("canRender") is True
                    and v.get("assetId") == key and v.get("stage") == "verify"
                    and v.get("state") == "succeeded" and v.get("usable") is True and "error" not in v)
    require(bool(registered) == allowed, "unsafe_registration" if registered else "missing registration")


def decode(path, rev):
    # Do not use the producer's frame list, counters, or decoding helpers.
    common = ["-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-i", str(path.resolve())]
    info = parse(subprocess.check_output(
        ["ffprobe", *common, "-show_entries",
         "stream=codec_type,time_base,duration_ts,width,height,sample_rate,channels:"
         "frame=stream_index,pts,duration,nb_samples", "-of", "json"], timeout=45))
    video, audio = info["streams"]
    require((video["width"], video["height"], audio["channels"], audio["sample_rate"])
            == (320, 180, 1, "48000"), "stream format")
    elapsed = [0, 0]
    for frame in info["frames"]:
        i = frame["stream_index"]
        stream = info["streams"][i]
        scale = Fraction(stream["time_base"]) * (25, 48000)[i]
        size = frame["nb_samples"] if i else 1
        require(frame["pts"] * scale == elapsed[i] and frame["duration"] * scale == size,
                f"PTS stream {i} at {elapsed[i]}")
        elapsed[i] += size
    for stream in info["streams"]:
        require(stream["duration_ts"] * Fraction(stream["time_base"]) * 1000000 == TOTALS[rev][2],
                "stream duration")
    counts(rev, *elapsed, TOTALS[rev][2])

    def read(*options):
        return subprocess.check_output(["ffmpeg", "-nostdin", "-xerror", *common, *options, "-"],
                                       timeout=45)

    pixels = read("-an", "-vf", "crop=320:2:0:8", "-fps_mode", "passthrough",
                  "-pix_fmt", "gray", "-f", "rawvideo")
    require(len(pixels) == elapsed[0] * 640, "decoded bytes")
    frames = []
    for offset in range(0, len(pixels), 640):
        code = sum((pixels[offset + 16 + 32 * i] > 128) << i for i in range(10))
        frames.append((chr(96 + (code >> 6)), code & 63))
    compare_frames(rev, frames)
    pcm = array.array("h", read("-vn", "-f", "s16le"))
    if sys.byteorder != "little":
        pcm.byteswap()
    require(len(pcm) == elapsed[1], "decoded samples")
    # Each whole second has one known sine. Ignore 0.1 s on each side for AAC transitions.
    for sec in range(len(pcm) // 48000):
        key = frames[sec * 25][0]
        hz = 300 + 30 * (ord(key) - 96)
        window = pcm[sec * 48000 + 4800:sec * 48000 + 43200]
        crossings = sum(a <= 0 < b for a, b in zip(window, window[1:]))
        require(abs(crossings - hz * 0.8) <= 2, f"tone at {sec}s")
    return dict(revision=rev, frames=len(frames), samples=len(pcm), durationUs=TOTALS[rev][2],
                starts=[[i, s, n] for i, (s, n) in enumerate(frames) if not i or n == 0],
                digestRef=sha(path))


def stage(folder, name, rev, ids, measured):
    request = load(folder / (name + ".request.jsonl"))
    events = [parse(line) for line in (folder / (name + ".events.jsonl")).read_text(
        encoding="utf8").splitlines()]
    require(request["revision"] == rev and request["stage"] == name and request["protocol"] == 1,
            "request revision/stage")
    require([item["assetId"] for item in request["inputs"]] == ids, "request order")
    require(events and all(e["type"] == "progress" for e in events[:-1]), "events")
    for event in events:
        require(all(event[k] == request[k] for k in ("jobId", "epoch", "stage")), "stale event")
    result = events[-1]
    require(result["type"] == "result" and result["assetIds"] == ids, "result order")
    require(all(result[k] == measured[k] for k in ("digestRef", "durationUs")), "result digest/duration")
    if name == "verify":
        counts(rev, result["frames"], result["samples"], request["durationUs"])
        require(request["inputs"][0]["digestRef"] == measured["digestRef"]
                and request["inputs"][0]["ref"] == "video.mp4", "verify input")
    else:
        require(result["outputRef"] == "video.mp4", "render output")
    return request


def replay(folder, sources):
    rows = load(folder / "bindings.json")
    bindings = {r["sourceId"]: r for r in rows}
    require(len(rows) == 10 and set(bindings) == set("abcdefghij")
            and len({r["assetId"] for r in rows}) == 10, "bindings")
    manifest = load(sources / "manifest.json")
    for key, row in bindings.items():
        entry = manifest["sources"][key]
        require(entry["ref"] == key + ".mov" and entry["digestRef"] == row["digestRef"]
                == sha(sources / entry["ref"]), "source digest " + key)
    output = []
    for rev in TOTALS:
        directory = folder / rev
        p = load(directory / "project.json")
        project(p, rev)
        measured = decode(directory / "render/video.mp4", rev)
        ids = [bindings[s]["assetId"] for s in ORDER]
        render = stage(directory, "render", rev, ids, measured)
        verify = stage(directory, "verify", rev, ["rendered"], measured)
        for key in ("jobId", "planId", "epoch", "attempt"):
            require(render[key] == verify[key], "stage mismatch " + key)
        for item, clip in zip(render["inputs"], p["clips"], strict=True):
            s = clip["id"]
            require(item["digestRef"] == bindings[s]["digestRef"] and item["ref"] == s + ".mov",
                    "render source")
            require(("inUs" in item) == ("outUs" in item) and
                    (item.get("inUs", 0), item.get("outUs", 2000000)) == (clip["inUs"], clip["outUs"]),
                    "render interval")
        output.append(dict(measured, jobId=render["jobId"], planId=render["planId"]))
    require(output[0]["jobId"] != output[1]["jobId"] and output[0]["planId"] != output[1]["planId"],
            "stale job/plan")
    return output


def download(job, rev, checksum):
    require(job["jobId"] and job["jobId"] == job["artifactId"]
            and job["revision"] == job["baseRevision"] == rev and job["sha256"] == checksum
            and job["state"] == "succeeded" and job["stage"] == "verify", "download binding")


def receipt(evidence, job, measured, manifest):
    rev, checksum = measured["revision"], measured["digestRef"]
    require(evidence["revision"] == rev and evidence["jobId"] == job
            and evidence["sha256"] == checksum and evidence["planId"]
            and type(evidence["epoch"]) is int and evidence["epoch"] > 0, "stale evidence")
    rows = evidence["bindings"]
    require([r["sourceId"] for r in rows] == list(ORDER), "binding order")
    registration(rows, evidence["current"], 1)
    for row in rows:
        require(row["durationUs"] == 2000000
                and row["digestRef"] == manifest[row["sourceId"]]["digestRef"], "source binding")
    for name, ids in [("render", [r["assetId"] for r in rows]), ("verify", ["rendered"])]:
        result = evidence[name + "Result"]
        require(result["type"] == "result" and result["jobId"] == job and result["stage"] == name
                and result["assetIds"] == ids and type(result["epoch"]) is int
                and result["epoch"] == evidence["epoch"]
                and result["digestRef"] == checksum and result["durationUs"] == measured["durationUs"],
                "stage receipt " + name)
    verified = evidence["verifyResult"]
    counts(rev, verified["frames"], verified["samples"], verified["durationUs"])


def verified_sources(sources):
    manifest = load(sources / "manifest.json")["sources"]
    for s in ORDER:
        require(sha(sources / (s + ".mov")) == manifest[s]["digestRef"], "manifest digest")
    return manifest


def takeover(record, evidence, measured):
    """FP12 single interruption after first claim, before rendering."""
    require(record["jobId"] == evidence["jobId"] == "export-recovery", "recovery job")
    for key, state, epoch, seq in (("interrupted", "running", 1, 2),
                                   ("recovered", "succeeded", 2, 5)):
        row = record[key]
        require(row["state"] == state and type(row["epoch"]) is int and type(row["seq"]) is int
                and (row["epoch"], row["seq"]) == (epoch, seq), key + " snapshot")
    require(record["recovered"]["digest"] == measured["digestRef"] == evidence["sha256"]
            and evidence["epoch"] == record["recovered"]["epoch"], "recovered receipt")


def recovered(folder, sources):
    record = load(folder / "recovery.json")
    evidence = load(folder / "r2-receipt.json")
    measured = decode(folder / "r2.mp4", "r2")
    takeover(record, evidence, measured)
    receipt(evidence, record["jobId"], measured, verified_sources(sources))
    return dict(measured, jobId=record["jobId"], epoch=evidence["epoch"],
                seq=record["recovered"]["seq"])


def downloads(folder, sources):
    manifest = verified_sources(sources)
    results = []
    for rev in TOTALS:
        record = load(folder / (rev + ".json"))
        project(record["project"], rev)
        measured = decode(folder / (rev + ".mp4"), rev)
        download(record["job"], rev, measured["digestRef"])
        job = record["job"]["jobId"]
        evidence = load(folder / (rev + "-receipt.json"))
        receipt(evidence, job, measured, manifest)
        results.append(dict(measured, jobId=job, planId=evidence["planId"]))
    require(all(results[0][k] != results[1][k] for k in ("jobId", "planId")), "reused job/plan")
    return results


def t08(folder, sources=None):
    """Verify the nine-task export failure and receipt-copy evidence."""
    raw = (folder / "counts.csv").read_bytes()
    encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    reader = csv.DictReader(raw.decode(encoding).splitlines())
    require(reader.fieldnames == ["revision", "job_id", "epoch", "state",
                                  "registered", "hashes", "receipts"], "counts header")
    rows = list(reader)
    require(len(rows) == 9, "task count")
    by_id = {}
    for row in rows:
        key = row["job_id"]
        require(re.fullmatch(r"export-[0-9a-f]{32}", key) and key not in by_id, "job id")
        require(row["revision"] in TOTALS and row["epoch"] == "1", "revision or epoch")
        require(row["state"] in ("succeeded", "failed"), "state")
        counts = (row["registered"], row["hashes"], row["receipts"])
        require(all(value in ("0", "1") for value in counts), "count flags")
        expected = ("1", "1", "1") if row["state"] == "succeeded" else ("0", "0", "0")
        require(counts == expected, "registration counts")
        by_id[key] = row
    require(sum(row["state"] == "succeeded" for row in rows) == 3
            and sum(row["state"] == "failed" for row in rows) == 6, "task states")
    require(sum(row["revision"] == "r1" for row in rows) == 8
            and sum(row["revision"] == "r2" for row in rows) == 1, "task revisions")
    require(sum(int(row["registered"]) for row in rows) == 3
            and sum(int(row["hashes"]) for row in rows) == 3
            and sum(int(row["receipts"]) for row in rows) == 3, "registered totals")

    record = load(folder / "t08.json")
    require(record["tasks"] == 9 and len(record["events"]) == 9, "evidence task count")
    specs = {name: spec for name, *spec in T08_CASES}
    cases = {}
    for event in record["events"]:
        case = event["case"]
        require(case in specs and case not in cases and event["jobId"] in by_id,
                "event case or job")
        rev, state, code, status, local = specs[case]
        row = by_id[event["jobId"]]
        require((event["revision"], event["epoch"], event["state"],
                 event["registered"], event["hashes"], event["receipts"])
                == (row["revision"], int(row["epoch"]), row["state"],
                    int(row["registered"]), int(row["hashes"]), int(row["receipts"])),
                "event counts")
        require((event["revision"], event["state"]) == (rev, state),
                "event revision or state")
        require(event["code"] == code and event["downloadStatus"] == status
                and event["localCopy"] is local, "event outcome")
        snapshot = event["snapshot"]
        require(snapshot["jobId"] == event["jobId"] and snapshot["revision"] == rev
                and snapshot["state"] == state, "event snapshot")
        if state == "failed":
            require("artifactId" not in snapshot and "sha256" not in snapshot
                    and snapshot.get("error", {}).get("code") == code, "failed job")
        else:
            digest = event.get("sha256", "")
            require(snapshot.get("artifactId") == event["jobId"]
                    and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
                    and snapshot.get("sha256") == digest
                    and event.get("X-Revision") == rev, "successful download")
        cases[case] = event
    require(set(cases) == set(specs), "missing or extra cases")
    baseline, retry, cut = (cases[name] for name in ("baseline", "copy_failure", "cut"))
    require(len({event["jobId"] for event in cases.values()}) == 9
            and baseline["sha256"] == retry["sha256"] != cut["sha256"], "artifact identities")
    require(record["previousBefore"] == record["previousAfter"] == baseline["sha256"],
            "previous download")
    warning = record.get("warning", "").split()
    require(warning and warning[0] == "RECEIPT_COPY_FAILED"
            and f"jobId={retry['jobId']}" in warning and "epoch=1" in warning
            and "state=succeeded" in warning and any(w.startswith("errno=") for w in warning),
            "copy warning")

    manifest = verified_sources(sources) if sources else None
    plan_ids = []
    for case, label in T08_SUCCESS.items():
        event = cases[case]
        rev, digest = event["revision"], event["sha256"]
        require(sha(folder / (label + ".mp4")) == digest, "download digest")
        snapshot = load(folder / (label + ".json"))
        require(snapshot["job"] == event["snapshot"], "job record")
        project(snapshot["project"], rev)
        receipt_record = load(folder / (label + "-receipt.json"))
        require(receipt_record["jobId"] == event["jobId"]
                and receipt_record["revision"] == rev and receipt_record["epoch"] == 1
                and receipt_record["sha256"] == digest and receipt_record.get("planId"),
                "receipt binding")
        if manifest:
            measured = dict(revision=rev, digestRef=digest, durationUs=TOTALS[rev][2])
            receipt(receipt_record, event["jobId"], measured, manifest)
        plan_ids.append(receipt_record["planId"])
    require(len(set(plan_ids)) == 3, "distinct plans")
    return dict(tasks=9, failed=6, succeeded=3, registered=3, hashes=3, receipts=3,
                cases=list(cases))


def browser(view, contract):
    project(view["before"], "r1")
    project(view["after"], "r2")
    for key in ("edit", "receipt"):
        require(json.dumps(view[key], sort_keys=True) == json.dumps(contract[key], sort_keys=True), key)
    require(set(view["uploads"]) == set("abcdefghij")
            and all(log and log[-1] == "验证通过" for log in view["uploads"].values()), "upload log")
    stale = view["stale"]
    require(stale["current"] == "r2" and stale["received"] == "r1"
            and stale["accepted"] is False, "stale current view")
    items = view["artifacts"]
    require([item["revision"] for item in items] == ["r1", "r2"]
            and all(item["jobId"] and item["jobId"] == item["artifactId"] for item in items)
            and items[0]["jobId"] != items[1]["jobId"], "browser artifacts")
    return dict(scope="browser-record", revisions=["r1", "r2"], staleAccepted=False)


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="mode", required=True)
    pair = sub.add_parser("replay")
    pair.add_argument("folder", type=Path)
    pair.add_argument("sources", type=Path)
    media = sub.add_parser("decode")
    media.add_argument("revision", choices=TOTALS)
    media.add_argument("file", type=Path)
    for name in ("downloads", "recovered"):
        backend = sub.add_parser(name)
        backend.add_argument("folder", type=Path)
        backend.add_argument("sources", type=Path)
    view = sub.add_parser("browser")
    view.add_argument("record", type=Path)
    view.add_argument("contract", type=Path)
    t08_check = sub.add_parser("t08")
    t08_check.add_argument("folder", type=Path)
    t08_check.add_argument("--sources", type=Path)
    args = parser.parse_args()
    try:
        if args.mode == "replay":
            result = replay(args.folder, args.sources)
        elif args.mode == "downloads":
            result = downloads(args.folder, args.sources)
        elif args.mode == "recovered":
            result = recovered(args.folder, args.sources)
        elif args.mode == "browser":
            result = browser(load(args.record), load(args.contract))
        elif args.mode == "t08":
            result = t08(args.folder, args.sources)
        else:
            result = decode(args.file, args.revision)
        print(json.dumps(result, indent=2))
    except (ValueError, TypeError, KeyError, IndexError, OSError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
