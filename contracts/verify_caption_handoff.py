"""Read-only check of one backend handoff and its real media trial output.

Reads the backend single-version r2/r3/r4 JSON, the registered r2 base video,
the media-engine report.json and the MP4s it references. Never renders or
rewrites any tested file. Synthetic E01 trial only.
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys

from caption_trial_checks import binding_for, plan_id
from e01_checks import require, same
from verify_caption_trial import inspect_video, load_fixtures

PROJECT = "synthetic-E01"
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")
REQUEST_KEYS = {
    "schemaVersion", "projectId", "simulated", "reviewOnly", "jobId",
    "revision", "baseVideoRevision", "sourceArtifactId", "planId",
    "profileRef", "mediaCase", "displayText", "lines", "observedFrames",
    "pcmSHA256", "project", "base", "profile", "words", "references",
    "visible", "baseVideo",
}
REPORT_KEYS = {
    "projectId", "simulated", "reviewOnly", "generated", "base",
    "sourceArtifactId", "baseFile", "profile", "fontSHA256", "runs", "checks",
}
RUN_KEYS = {
    "revision", "jobId", "planId", "sourceArtifactId", "baseVideoRevision",
    "profileRef", "mediaCase", "displayText", "lines", "expectedFrames",
    "observedFrames", "pcmSHA256", "frames", "samples", "sha256", "file",
    "minIoU", "changedPixels", "changedPixelsMatch", "oldChangedPixelsMatch",
    "newChangedPixelsMatch", "glyphCount", "minGlyphCoverage", "weakest",
    "glyphs", "binding",
}
GLYPH_KEYS = {
    "id", "line", "offset", "glyph", "frame", "matched", "expected", "minCoverage",
}
FLOAT_KEYS = {
    "minIoU", "changedPixelsMatch", "oldChangedPixelsMatch", "newChangedPixelsMatch",
    "minGlyphCoverage",
}
RECEIPT_COMPACT_FIELDS = (
    "revision", "baseVideoRevision", "jobId", "planId", "profileRef", "mediaCase",
    "displayText", "lines", "observedFrames", "pcmSHA256", "sourceArtifactId",
)
RECEIPT_COMPACT_KEYS = set(RECEIPT_COMPACT_FIELDS) | {"result"}
RESULT_KEYS = {
    "jobId", "revision", "baseRevision", "planId", "profileRef", "seq",
    "state", "stage", "artifactId", "sha256",
}
BACKEND_RECEIPT_KEYS = {
    "jobId", "epoch", "revision", "planId", "bindings", "renderResult",
    "verifyResult", "sha256", "current",
}
BACKEND_JOB_KEYS = {
    "jobId", "baseRevision", "revision", "seq", "state", "stage",
    "artifactId", "sha256",
}
BINDING_KEYS = {
    "sourceId", "assetId", "digestRef", "durationUs", "permissionVersion",
    "verificationEpoch",
}
HEX32 = re.compile(r"[0-9a-f]{32}")
HEX64 = re.compile(r"[0-9a-f]{64}")


def read(path):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "DUPLICATE_KEY")
        return obj

    return json.loads(path.read_text(encoding="utf8"), object_pairs_hook=unique)


def load_media(media_dir, font=None):
    if font is not None:
        os.environ["FP_FONT"] = str(Path(font).resolve())
    require(bool(os.environ.get("FP_FONT")), "MISSING_FONT")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(media_dir).resolve()))
    import captions as media
    from streaming import digest
    return media, digest


def check_request(media, words, rev, request, e01, captions, history, trial):
    """Validate one backend single-version JSON against the shared fixtures and media."""
    row = next(r for r in trial["runs"] if r["revision"] == rev)
    require(isinstance(request, dict) and set(request) == REQUEST_KEYS, "INVALID_REQUEST")
    require(type(request["schemaVersion"]) is int and request["schemaVersion"] == 1
            and request["projectId"] == PROJECT and request["simulated"] is True
            and request["reviewOnly"] is True, "SCOPE")
    require(request["revision"] == rev and request["baseVideoRevision"] == "r2"
            and request["baseVideo"] == "base.mp4", "BINDING")

    project = e01["editedProject"] if rev == "r2" else history[rev]
    same(request["project"], project, "SNAPSHOT")
    require(request["project"]["revision"] == rev, "SNAPSHOT")
    same(request["base"], trial["base"], "BASE")
    same(request["profile"], trial["profile"], "PROFILE")
    require(request["profileRef"] == trial["profile"]["profileRef"], "PROFILE")
    same(request["words"], captions["words"], "WORDS")

    binding = binding_for(trial, row, project, captions)
    same(request["references"], binding["references"], "REFERENCES")
    same(request["visible"], binding["visible"], "PLAN")
    same(request["lines"], row["lines"], "TEXT")
    require(request["displayText"] == row["displayText"], "TEXT")
    same(request["observedFrames"], row["observedFrames"], "FRAMES")
    require(request["pcmSHA256"] == trial["base"]["pcmSHA256"], "AUDIO")
    require(request["mediaCase"] == row["mediaCase"], "BINDING")
    require(request["planId"] == row["planId"] == plan_id(binding), "PLAN")

    cues = tuple(media.Caption(**dict(c, wordIds=tuple(c["wordIds"])))
                 for c in binding["references"])
    plan = media.compile_cues(project, words, cues)
    same(plan["references"], binding["references"], "compiled references")
    visible = [{k: c[k] for k in ("id", "projectUs", "frames", "lines")}
               for c in plan["visible"]]
    same(visible, binding["visible"], "compiled layout")
    require(plan["reviewOnly"] is True, "plan")

    require(isinstance(request["jobId"], str) and IDENTIFIER.fullmatch(request["jobId"]), "JOB")
    require(isinstance(request["sourceArtifactId"], str)
            and IDENTIFIER.fullmatch(request["sourceArtifactId"])
            and request["sourceArtifactId"] != trial["base"]["artifactId"], "BASE_ARTIFACT")
    require(request["jobId"] == f"trial-{rev}-{request['sourceArtifactId']}", "JOB")
    return binding, row


def check_registration(folder, source, base_sha, trial, e01, digest):
    """Cross-check optional backend ordinary r2 registration evidence strictly."""
    folder = Path(folder)
    entry_path, receipt_path = folder / "r2.json", folder / "r2-receipt.json"
    require(entry_path.is_file() and receipt_path.is_file(), "MISSING_REGISTRATION")
    entry = read(entry_path)
    require(isinstance(entry, dict) and set(entry) == {"job", "project"}, "BASE_REGISTRATION")
    job, project = entry["job"], entry["project"]
    same(project, e01["editedProject"], "BASE_SNAPSHOT")
    require(isinstance(job, dict) and set(job) == BACKEND_JOB_KEYS, "BASE_REGISTRATION")
    require(job["jobId"] == job["artifactId"] == source
            and job["revision"] == job["baseRevision"] == "r2"
            and job["state"] == "succeeded" and job["stage"] == "verify"
            and job["sha256"] == base_sha
            and type(job["seq"]) is int and 0 < job["seq"] < 2**53,
            "BASE_REGISTRATION")

    receipt = read(receipt_path)
    require(isinstance(receipt, dict) and set(receipt) == BACKEND_RECEIPT_KEYS,
            "BASE_RECEIPT")
    require(receipt["jobId"] == source and receipt["revision"] == "r2"
            and receipt["sha256"] == base_sha
            and type(receipt["epoch"]) is int and 0 < receipt["epoch"] < 2**53
            and isinstance(receipt["planId"], str)
            and HEX32.fullmatch(receipt["planId"]) is not None,
            "BASE_RECEIPT")
    clips = project["clips"]
    source_durations = {item["sourceId"]: item["durationUs"]
                        for item in e01["imports"]}
    bindings, current = receipt["bindings"], receipt["current"]
    require(isinstance(bindings, list) and isinstance(current, list)
            and len(bindings) == len(current) == len(clips), "BASE_RECEIPT")
    asset_ids, by_source = [], {}
    for clip, binding in zip(clips, bindings):
        require(isinstance(binding, dict) and set(binding) == BINDING_KEYS,
                "BASE_RECEIPT")
        require(binding["sourceId"] == clip["id"] == clip["assetId"]
                and isinstance(binding["sourceId"], str), "BASE_RECEIPT")
        require(isinstance(binding["assetId"], str)
                and HEX32.fullmatch(binding["assetId"]) is not None, "BASE_RECEIPT")
        require(isinstance(binding["digestRef"], str)
                and HEX64.fullmatch(binding["digestRef"]) is not None, "BASE_RECEIPT")
        require(type(binding["durationUs"]) is int
                and binding["durationUs"] == source_durations.get(binding["sourceId"]),
                "BASE_RECEIPT")
        require(all(type(binding[key]) is int and 0 < binding[key] < 2**53
                    for key in ("permissionVersion", "verificationEpoch")),
                "BASE_RECEIPT")
        require(binding["sourceId"] not in by_source, "BASE_RECEIPT")
        by_source[binding["sourceId"]] = binding
        asset_ids.append(binding["assetId"])
    require(len(set(asset_ids)) == len(asset_ids), "BASE_RECEIPT")
    # Backend emits the current authorization audit in source ID order.
    audit = []
    for source_id in sorted(by_source):
        binding = by_source[source_id]
        audit.append({
            **binding, "canRead": True, "canRender": True,
            "verification": {"assetId": binding["assetId"], "stage": "verify",
                             "state": "succeeded", "usable": True},
        })
    same(current, audit, "BASE_RECEIPT")

    # Compare entire JSON objects to reject extra keys and bool/int aliases.
    # The render follows clip order. Verification consumes only its output.
    common = {
        "type": "result", "epoch": receipt["epoch"], "jobId": source,
        "warnings": [], "digestRef": base_sha, "engineVersion": "synthetic-2",
        "durationUs": sum(clip["outUs"] - clip["inUs"] for clip in clips),
    }
    same(receipt["renderResult"], {
        **common, "stage": "render", "assetIds": asset_ids, "outputRef": "video.mp4",
    }, "BASE_RECEIPT")
    same(receipt["verifyResult"], {
        **common, "stage": "verify", "assetIds": ["rendered"],
        "frames": trial["base"]["frames"], "samples": trial["base"]["samples"],
    }, "BASE_RECEIPT")
    shipped = folder / "r2.mp4"
    if shipped.exists():
        require(shipped.is_file() and digest(shipped) == base_sha, "BASE_REGISTRATION")


def close(left, right, reason):
    require(type(left) in (int, float) and abs(float(left) - float(right)) <= 1e-9, reason)


def check_glyphs(reported, computed, count):
    require(isinstance(reported, list) and len(reported) == len(computed) == count, "glyphs")
    by_key, seen = {}, set()

    def key(entry):
        require(isinstance(entry, dict) and set(entry) == GLYPH_KEYS, "glyphs")
        require(type(entry["line"]) is int and type(entry["offset"]) is int
                and type(entry["frame"]) is int and type(entry["matched"]) is int
                and type(entry["expected"]) is int and entry["expected"] > 0,
                "glyphs")
        require(isinstance(entry["id"], str) and isinstance(entry["glyph"], str), "glyphs")
        return (entry["id"], entry["line"], entry["offset"], entry["glyph"], entry["frame"])

    for entry in reported:
        k = key(entry)
        require(k not in seen, "glyphs duplicate")
        seen.add(k)
        by_key[k] = entry
    for entry in computed:
        k = key(entry)
        other = by_key.get(k)
        require(other is not None, "glyphs")
        for field in ("matched", "expected"):
            same(other[field], entry[field], "glyphs")
        close(other["minCoverage"], entry["minCoverage"], "glyphs")


def check_result_download(holder, request, trial, actual, rev):
    if "result" in holder:
        result = holder["result"]
        require(isinstance(result, dict) and set(result) == RESULT_KEYS, "RESULT")
        require(result["jobId"] == result["artifactId"] == request["jobId"]
                and result["revision"] == result["baseRevision"] == rev
                and result["planId"] == request["planId"]
                and result["profileRef"] == request["profileRef"]
                and type(result["seq"]) is int and 0 < result["seq"] < 2**53
                and result["state"] == "succeeded" and result["stage"] == "verify"
                and result["sha256"] == actual and actual != trial["base"]["sha256"],
                "RESULT")
    if "download" in holder:
        same(holder["download"], {"artifactId": request["jobId"], "X-Revision": rev,
                                  "ETag": '"' + actual + '"', "sha256": actual}, "DOWNLOAD")


def full_row(keys):
    return RUN_KEYS <= keys and keys - RUN_KEYS <= {"result", "download"}


def check_report_run(media, digest, row, request, binding, trial, output, contract_row):
    rev = request["revision"]
    for key in ("revision", "jobId", "planId", "sourceArtifactId", "baseVideoRevision",
                "profileRef", "mediaCase", "displayText", "lines",
                "observedFrames", "pcmSHA256"):
        same(row[key], request[key], "RECEIPT_" + key)
    same(row["expectedFrames"], request["observedFrames"], "RECEIPT_expectedFrames")
    require(row["baseVideoRevision"] == "r2"
            and row["profileRef"] == trial["profile"]["profileRef"], "RECEIPT_BINDING")
    same(row["frames"], trial["base"]["frames"], "RECEIPT_FRAMES")
    same(row["samples"], trial["base"]["samples"], "RECEIPT_SAMPLES")
    same(row["binding"], binding, "RECEIPT_BINDING")
    require(row["planId"] == plan_id(row["binding"]) == plan_id(binding), "RECEIPT_PLAN")

    name = row["file"]
    require(isinstance(name, str) and Path(name).name == name and name not in (".", "..")
            and "/" not in name and "\\" not in name, "RECEIPT_FILE")
    require(name == request["jobId"] + "-export.mp4", "RECEIPT_FILE")
    path = output / name
    require(path.is_file() and not path.is_symlink()
            and path.resolve().parent == output.resolve(), "MISSING_OUTPUT_FILE")

    actual = digest(path)
    require(isinstance(row["sha256"], str) and re.fullmatch("[0-9a-f]{64}", row["sha256"])
            and actual == row["sha256"], "DIGEST")

    # Inspect the supplied bytes before trusting any receipt metrics or timestamps.
    metrics = inspect_video(media, path, binding, request, trial, detail=True)
    for key in FLOAT_KEYS:
        close(row[key], metrics[key], "RECEIPT_" + key)
    same(row["observedFrames"], metrics["observedFrames"], "RECEIPT_observedFrames")
    same(row["pcmSHA256"], metrics["pcmSHA256"], "RECEIPT_pcmSHA256")
    same(row["glyphCount"], metrics["glyphCount"], "RECEIPT_glyphCount")
    same(row["changedPixels"], metrics["changedPixels"], "RECEIPT_changedPixels")
    same(row["weakest"], metrics["weakest"], "RECEIPT_weakest")
    check_glyphs(row["glyphs"], metrics["glyphs"], metrics["glyphCount"])

    expected = contract_row["result"]["sha256"]
    require(actual == row["sha256"] == expected
            == contract_row["download"]["sha256"], "DIGEST")
    check_result_download(row, request, trial, actual, rev)
    return dict(metrics, sha256=actual, file=name)


def check_report(media, digest, report, requests, bindings, trial, output):
    require(isinstance(report, dict) and set(report) == REPORT_KEYS, "INVALID_REPORT")
    require(report["projectId"] == PROJECT and report["simulated"] is True
            and report["reviewOnly"] is True, "SCOPE")
    same(report["generated"], ["r4", "r3", "r2"], "ORDER")
    same(report["base"], trial["base"], "BASE")
    same(report["profile"], trial["profile"], "PROFILE")
    require(report["fontSHA256"] == trial["profile"]["fontSHA256"], "PROFILE")
    source = requests["r2"]["sourceArtifactId"]
    require(report["sourceArtifactId"] == source, "BASE_ARTIFACT")
    runs = report["runs"]
    require(isinstance(runs, list) and len(runs) == 3, "RUNS")
    same([row.get("revision") if isinstance(row, dict) else None for row in runs],
         ["r2", "r3", "r4"], "RUNS")

    require(all(full_row(set(row)) for row in runs), "INVALID_RECEIPT")
    results = {}
    for row in runs:
        rev = row["revision"]
        contract_row = next(r for r in trial["runs"] if r["revision"] == rev)
        results[rev] = check_report_run(media, digest, row, requests[rev],
                                        bindings[rev], trial, output, contract_row)

    require(results["r2"]["sha256"] == results["r4"]["sha256"], "UNDO_BYTES")
    require(results["r3"]["sha256"] != results["r2"]["sha256"], "CORRECTION_BYTES")
    require(results["r2"]["file"] != results["r4"]["file"], "UNDO_FILE")
    checks = report["checks"]
    require(isinstance(checks, dict) and set(checks) == {
        "correction", "undo", "framesMatchPlan", "audioMatchesBase",
        "basePreserved", "planIdsDistinct"}, "CHECKS")
    old_text, new_text = requests["r2"]["displayText"], requests["r3"]["displayText"]
    correction = checks["correction"]
    require(isinstance(correction, dict) and set(correction) == {
        "from", "to", "oldText", "newText", "changedPixels", "newMatch", "oldMatch"},
        "CHECKS")
    same(correction["from"], "r2", "CHECKS")
    same(correction["to"], "r3", "CHECKS")
    require(correction["oldText"] == old_text and correction["newText"] == new_text,
            "CHECKS")
    same(correction["changedPixels"], results["r3"]["changedPixels"], "CHECKS")
    close(correction["newMatch"], results["r3"]["newChangedPixelsMatch"], "CHECKS")
    close(correction["oldMatch"], results["r3"]["oldChangedPixelsMatch"], "CHECKS")
    undo = checks["undo"]
    require(isinstance(undo, dict) and set(undo) == {
        "from", "to", "restoredText", "matchesR2Sha256"}, "CHECKS")
    same(undo, {"from": "r3", "to": "r4", "restoredText": requests["r4"]["displayText"],
                "matchesR2Sha256": True}, "CHECKS")
    for key in ("framesMatchPlan", "audioMatchesBase", "basePreserved", "planIdsDistinct"):
        require(checks[key] is True, "CHECKS")
    return results


def check_receipts(output, receipts_dir, requests, trial, report, results):
    folder = Path(receipts_dir).resolve() if receipts_dir is not None else output
    paths = {rev: folder / (rev + "-receipt.json") for rev in ("r2", "r3", "r4")}
    present = [rev for rev, path in paths.items() if path.is_file()]
    if not present:
        if receipts_dir is not None:
            raise ValueError("MISSING_RECEIPTS")
        return []
    require(len(present) == 3, "MISSING_RECEIPTS")
    report_runs = {row["revision"]: row for row in report["runs"]}
    for rev in ("r2", "r3", "r4"):
        request, actual = requests[rev], results[rev]["sha256"]
        require(paths[rev].is_file(), "MISSING_RECEIPT_" + rev.upper())
        receipt = read(paths[rev])
        require(isinstance(receipt, dict), "INVALID_RECEIPT")
        keys = set(receipt)
        if ("result" in receipt and RECEIPT_COMPACT_KEYS <= keys
                and keys - RECEIPT_COMPACT_KEYS <= {"download"}):
            for key in RECEIPT_COMPACT_FIELDS:
                same(receipt[key], request[key], "RECEIPT_" + key)
            require(receipt["baseVideoRevision"] == "r2", "RECEIPT_BINDING")
        elif full_row(keys):
            same({key: receipt[key] for key in RUN_KEYS},
                 {key: report_runs[rev][key] for key in RUN_KEYS}, "RECEIPT_ROW")
        else:
            raise ValueError("INVALID_RECEIPT")
        check_result_download(receipt, request, trial, actual, rev)
        for key in ("result", "download"):
            if key in receipt and key in report_runs[rev]:
                same(receipt[key], report_runs[rev][key], "RECEIPT_" + key)
    return ["r2", "r3", "r4"]


def verify(media_dir, handoff_dir, output_dir, base=None, registration=None,
           font=None, receipts=None):
    media, digest = load_media(media_dir, font)
    e01, captions, history, trial = load_fixtures()
    font_path = os.environ.get("FP_FONT")
    require(bool(font_path) and Path(font_path).is_file(), "MISSING_FONT")
    require(digest(font_path) == trial["profile"]["fontSHA256"], "FONT_MISMATCH")

    handoff = Path(handoff_dir).resolve()
    output = Path(output_dir).resolve()
    require(handoff.is_dir(), "MISSING_HANDOFF")
    require(output.is_dir(), "MISSING_OUTPUT")
    words = media.simulate()
    from dataclasses import asdict
    same([asdict(w) for w in words], captions["words"], "mock transcript")

    requests, bindings = {}, {}
    for rev in ("r2", "r3", "r4"):
        path = handoff / (rev + ".json")
        require(path.is_file(), "MISSING_" + rev.upper())
        request = read(path)
        binding, _ = check_request(media, words, rev, request, e01, captions, history, trial)
        requests[rev], bindings[rev] = request, binding
    require(len({r["jobId"] for r in requests.values()}) == 3, "DUPLICATE_JOB")
    require(len({r["planId"] for r in requests.values()}) == 3, "DUPLICATE_PLAN")
    source = requests["r2"]["sourceArtifactId"]
    require(all(r["sourceArtifactId"] == source for r in requests.values()),
            "BASE_ID_MISMATCH")

    base_path = Path(base).resolve() if base is not None else handoff / requests["r2"]["baseVideo"]
    require(base_path.is_file(), "MISSING_BASE")
    base_before = digest(base_path)
    require(base_before == trial["base"]["sha256"], "BASE_DIGEST")
    _, base_pcm = media.media_check(base_path, trial["base"]["frames"])
    require(base_pcm == trial["base"]["pcmSHA256"], "BASE_AUDIO")

    registration_status = "not_provided"
    reg_folder = Path(registration).resolve() if registration is not None else handoff / "ordinary"
    if registration is not None or reg_folder.is_dir():
        check_registration(reg_folder, source, base_before, trial, e01, digest)
        registration_status = "verified"

    report_path = output / "report.json"
    require(report_path.is_file(), "MISSING_REPORT")
    report = read(report_path)
    require(isinstance(report, dict), "INVALID_REPORT")
    same(report.get("baseFile"), {
        "sha256": base_before, "pcmSHA256": base_pcm,
        "frames": trial["base"]["frames"], "samples": trial["base"]["samples"],
    }, "BASE")
    results = check_report(media, digest, report, requests, bindings, trial, output)
    receipts_status = check_receipts(output, receipts, requests, trial, report, results)
    require(digest(base_path) == base_before, "BASE_CHANGED")

    return {
        "sourceArtifactId": source,
        "registration": registration_status,
        "receipts": receipts_status,
        "base": {"sha256": base_before, "pcmSHA256": base_pcm,
                 "frames": trial["base"]["frames"], "samples": trial["base"]["samples"]},
        "runs": [{
            "revision": rev, "jobId": requests[rev]["jobId"],
            "planId": requests[rev]["planId"], "sha256": results[rev]["sha256"],
            "file": results[rev]["file"], "minIoU": results[rev]["minIoU"],
            "changedPixelsMatch": results[rev]["changedPixelsMatch"],
            "minGlyphCoverage": results[rev]["minGlyphCoverage"],
            "glyphCount": results[rev]["glyphCount"],
        } for rev in ("r2", "r3", "r4")],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path, help="trusted 37eabea experiments/media-engine directory")
    parser.add_argument("handoff", type=Path,
                        help="backend handoff directory with r2/r3/r4 JSON and base.mp4")
    parser.add_argument("output", type=Path,
                        help="media trial output directory with report.json and rendered MP4s")
    parser.add_argument("--base", type=Path, help="base video path (default handoff/baseVideo)")
    parser.add_argument("--registration", type=Path,
                        help="backend ordinary evidence directory with r2.json and r2-receipt.json")
    parser.add_argument("--receipts", type=Path,
                        help="directory with independent r2/r3/r4-receipt.json files "
                             "(default output dir when present)")
    parser.add_argument("--font", type=Path, help="font path (default FP_FONT)")
    args = parser.parse_args()
    try:
        result = verify(args.media, args.handoff, args.output, args.base,
                        args.registration, args.font, args.receipts)
    except (ValueError, AssertionError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(1)
    print(json.dumps(result, ensure_ascii=False, indent=2))
