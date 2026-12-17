"""FP04/FP08. Exercise the offline caption trial command on synthetic E01 handoff JSON.

Usage: python -B test_caption_trial.py EVIDENCE_DIR [BACKEND_HANDOFF_DIR]
EVIDENCE_DIR contains r2/project.json and r2/render/video.mp4 from E01.
Without BACKEND_HANDOFF_DIR the backend-style handoff is synthesized locally.
"""

import argparse
import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from captions import CORRECT, CUES, Caption, Word, compile_cues, correct, layout, simulate
from streaming import digest
from test_captions import R2

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path(__file__).with_name("caption_trial.py")

BASE = {
    "artifactId": "clean-r2",
    "revision": "r2",
    "frames": 275,
    "samples": 528000,
    "sha256": "5ebd663181e13a9334a6beb79c0b07631d7d170f99d94de6495142df3c446f43",
    "pcmSHA256": "97e7584146a75556d8deef152e35cecc256e3dcc3c2ee0a01a5e2c461616ba3e",
}
PROFILE = {
    "profileRef": "mock-footer-180p25-v1",
    "engineVersion": "37eabea",
    "mode": "export",
    "width": 320,
    "height": 180,
    "fps": 25,
    "styleRef": "mock-footer-v1",
    "fontSHA256": "2c76254f6fc379fddfce0a7e84fb5385bb135d3e399294f6eeb6680d0365b74b",
    "fontPx": 15,
    "crf": 16,
}
EXPECTED = {
    "r2": {
        "planId": "c9c6eed97abcb5b13c501930f1e0ab9c158439e295437b077739ba15de9b607d",
        "sha256": "306d16c910c894b86855dba7fd90cafa45bc1a10cc9e45db15129d16d2f9867b",
        "text": "第三步，复查 PDF 文牛是否能打开。",
        "pdfLines": ["第三步，复查 PDF 文牛", "是否能打开。"],
    },
    "r3": {
        "planId": "a0477e9d8ea48b96ab753462399de64412fbf839ab42419dba1fb51240d511a4",
        "sha256": "a99fd2efcc3e41b36046040d0aad84ccfd6b095455d255642201ee9e2cd27fed",
        "text": "第三步，复查 PDF 文件是否能打开。",
        "pdfLines": ["第三步，复查 PDF 文件", "是否能打开。"],
    },
    "r4": {
        "planId": "929f7bae3039975efa18a03f9b14c8ed399e1d601eb1199f076fb553be2a1714",
        "sha256": "306d16c910c894b86855dba7fd90cafa45bc1a10cc9e45db15129d16d2f9867b",
        "text": "第三步，复查 PDF 文牛是否能打开。",
        "pdfLines": ["第三步，复查 PDF 文牛", "是否能打开。"],
    },
}
FINGERPRINTS = {
    "worker.py": "70937dfa881a9d87627cdc5cb467fe36ea4fd58e2829bb89e65889de4492c35d",
    "run.py": "a54b1b4dcfe693d1021e24d616ce3f8dc2deb58874799e5c8bb602fe3d9a700d",
    "streaming.py": "acce22d61d63600e194dfdca5a30238176af516917397e6895cf3e34c6f71694",
    "timeline.py": "8bc749d9a33c80ccbf8d692c3726d4a49d921000076dd796f647efbf9746521b",
}
HERE = Path(__file__).resolve().parent


def plan_id(binding):
    raw = json.dumps(binding, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf8")).hexdigest()


def word_list():
    return [dict(w.__dict__) for w in simulate()]


def reference_list():
    return [
        {
            "id": c.id,
            "clipId": c.clipId,
            "transcriptRef": c.transcriptRef,
            "wordIds": list(c.wordIds),
            "displayText": c.displayText,
            "styleRef": c.styleRef,
        }
        for c in CUES
    ]


def snapshot(evidence):
    project = json.loads((evidence / "r2/project.json").read_text(encoding="utf8"))
    assert project["projectId"] == "synthetic-E01" and project["revision"] == "r2"
    assert "caption" not in project and project["overlays"] == []
    assert [c["id"] for c in project["clips"]] == ["a", "j", "g", "d", "h", "i"]
    return project


def build_requests(evidence, job_ids=None, source_id="clean-r2"):
    base_project = snapshot(evidence)
    words = word_list()
    refs = reference_list()
    old_pdf = next(r for r in refs if r["id"] == "pdf")
    corrected = correct(CUES, "pdf", CORRECT)
    new_pdf = next(
        {
            "id": c.id,
            "clipId": c.clipId,
            "transcriptRef": c.transcriptRef,
            "wordIds": list(c.wordIds),
            "displayText": c.displayText,
            "styleRef": c.styleRef,
        }
        for c in corrected
        if c.id == "pdf"
    )
    projects = {
        "r2": base_project,
        "r3": dict(copy.deepcopy(base_project), revision="r3", caption=dict(new_pdf)),
        "r4": dict(copy.deepcopy(base_project), revision="r4", caption=dict(old_pdf)),
    }
    words_typed = tuple(Word(**w) for w in words)
    requests = {}
    for rev in ("r2", "r3", "r4"):
        project = projects[rev]
        version_refs = [dict(project.get("caption", ref)) if ref["id"] == "pdf" else dict(ref) for ref in refs]
        cues = tuple(Caption(**dict(r, wordIds=tuple(r["wordIds"]))) for r in version_refs)
        plan = compile_cues(project, words_typed, cues)
        visible = [
            {k: c[k] for k in ("id", "projectUs", "frames", "lines")}
            for c in plan["visible"]
        ]
        binding = {
            "project": project,
            "base": copy.deepcopy(BASE),
            "profile": copy.deepcopy(PROFILE),
            "words": words,
            "references": version_refs,
            "visible": visible,
        }
        job_id = (job_ids or {}).get(rev, "trial-" + rev)
        requests[rev] = {
            "revision": rev,
            "jobId": job_id,
            "planId": plan_id(binding),
            "profileRef": PROFILE["profileRef"],
            "baseVideoRevision": "r2",
            "sourceArtifactId": source_id,
            "mediaCase": "r2-corrected" if rev == "r3" else "r2-regular",
            "project": project,
            "base": copy.deepcopy(BASE),
            "profile": copy.deepcopy(PROFILE),
            "words": words,
            "references": refs,
            "visible": visible,
            "displayText": next(r for r in version_refs if r["id"] == "pdf")["displayText"],
            "lines": {c["id"]: c["lines"] for c in visible},
            "observedFrames": {c["id"]: c["frames"] for c in visible},
            "pcmSHA256": BASE["pcmSHA256"],
        }
        assert requests[rev]["displayText"] == EXPECTED[rev]["text"]
        assert requests[rev]["lines"]["pdf"] == EXPECTED[rev]["pdfLines"]
        assert requests[rev]["planId"] == EXPECTED[rev]["planId"]
    return requests, base_project, words, refs


def make_handoff(directory, evidence, job_ids=None, source_id="clean-r2"):
    directory.mkdir(parents=True, exist_ok=True)
    requests, _, _, _ = build_requests(evidence, job_ids, source_id)
    shutil.copyfile(evidence / "r2/render/video.mp4", directory / "base.mp4")
    for rev in ("r2", "r3", "r4"):
        (directory / f"{rev}.json").write_text(
            json.dumps(requests[rev], ensure_ascii=False, indent=2), encoding="utf8"
        )
    return directory, requests


def call(handoff, out):
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), str(handoff), str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    lines = [line for line in proc.stdout.splitlines() if line[:3] in ("r2 ", "r3 ", "r4 ")]
    return proc, lines


def check_report(report, out, requested, base_file_before):
    assert report["projectId"] == "synthetic-E01"
    assert report["simulated"] is True and report["reviewOnly"] is True
    assert report["generated"] == ["r4", "r3", "r2"]
    assert report["base"] == BASE
    source_id = requested["r2"]["sourceArtifactId"]
    assert report["sourceArtifactId"] == source_id
    assert report["profile"] == PROFILE
    assert report["baseFile"]["sha256"] == BASE["sha256"]
    assert report["baseFile"]["pcmSHA256"] == BASE["pcmSHA256"]
    assert (report["baseFile"]["frames"], report["baseFile"]["samples"]) == (275, 528000)
    assert [run["revision"] for run in report["runs"]] == ["r2", "r3", "r4"]
    expected_frames = {k: [a, b] for k, (a, b) in R2.items()}
    for run in report["runs"]:
        rev = run["revision"]
        expected = EXPECTED[rev]
        assert run["planId"] == expected["planId"]
        assert run["jobId"] == requested[rev]["jobId"]
        assert run["sourceArtifactId"] == source_id
        assert run["baseVideoRevision"] == "r2"
        assert run["displayText"] == expected["text"]
        assert run["lines"]["pdf"] == expected["pdfLines"]
        version_refs = [
            dict(requested[rev]["project"].get("caption", r)) if r["id"] == "pdf" else r
            for r in requested[rev]["references"]
        ]
        visible_ids = {c["id"] for c in run["binding"]["visible"]}
        assert run["lines"] == {
            r["id"]: layout(r["displayText"])
            for r in version_refs
            if r["id"] in visible_ids
        }
        assert run["expectedFrames"] == expected_frames
        assert run["observedFrames"] == expected_frames
        assert run["pcmSHA256"] == BASE["pcmSHA256"]
        assert (run["frames"], run["samples"]) == (275, 528000)
        assert run["sha256"] == expected["sha256"]
        assert digest(out / run["file"]) == expected["sha256"]
        receipt = json.loads((out / f"{rev}-receipt.json").read_text(encoding="utf8"))
        fields = ("revision", "baseVideoRevision", "jobId", "planId", "profileRef",
                  "mediaCase", "displayText", "lines", "observedFrames", "pcmSHA256",
                  "sourceArtifactId")
        job = requested[rev]["jobId"]
        checksum = expected["sha256"]
        assert receipt == {
            **{key: requested[rev][key] for key in fields},
            "result": {
                "jobId": job, "artifactId": job, "revision": rev, "baseRevision": rev,
                "planId": expected["planId"], "profileRef": PROFILE["profileRef"],
                "seq": 1, "state": "succeeded", "stage": "verify", "sha256": checksum,
            },
            "download": {
                "artifactId": job, "X-Revision": rev,
                "ETag": f'"{checksum}"', "sha256": checksum,
            },
        }
        assert type(receipt["result"]["seq"]) is int
        assert run["minIoU"] >= 0.90
        assert run["glyphCount"] == 62
        assert run["minGlyphCoverage"] >= 0.90
        assert len(run["glyphs"]) == 62
        assert run["weakest"]["glyph"]
        assert run["changedPixels"] == 49
        assert plan_id(run["binding"]) == run["planId"]
        if rev == "r3":
            assert run["newChangedPixelsMatch"] >= 0.90
            assert run["oldChangedPixelsMatch"] < 0.90
            assert run["changedPixelsMatch"] == run["newChangedPixelsMatch"]
        else:
            assert run["oldChangedPixelsMatch"] >= 0.90
            assert run["newChangedPixelsMatch"] < 0.90
            assert run["changedPixelsMatch"] == run["oldChangedPixelsMatch"]
    checks = report["checks"]
    assert checks["correction"]["changedPixels"] == 49
    assert checks["correction"]["newMatch"] >= 0.90
    assert checks["undo"]["matchesR2Sha256"] is True
    assert checks["framesMatchPlan"] is True
    assert checks["audioMatchesBase"] is True
    assert checks["basePreserved"] is True
    assert checks["planIdsDistinct"] is True
    assert (out / "report.json").is_file()
    assert base_file_before == BASE["sha256"]


def check_fingerprints():
    for name, expected in FINGERPRINTS.items():
        assert digest(HERE / name) == expected, name


def check_negative(evidence, root):
    handoff, requests = make_handoff(root / "bad-metadata", evidence)
    for key, value, reason in (
        ("schemaVersion", True, "INVALID_SCHEMA"),
        ("schemaVersion", 2, "INVALID_SCHEMA"),
        ("projectId", "other", "PROJECT_MISMATCH"),
        ("simulated", 1, "SCOPE_MISMATCH"),
        ("reviewOnly", False, "SCOPE_MISMATCH"),
        ("baseVideo", "other.mp4", "INVALID_BASE_VIDEO"),
        ("sourceArtifactId", "different", "BASE_ID_MISMATCH"),
        ("jobId", requests["r2"]["jobId"], "DUPLICATE_JOB_ID"),
    ):
        changed = dict(requests["r3"], **{key: value})
        (handoff / "r3.json").write_text(json.dumps(changed), encoding="utf8")
        out = root / "bad-metadata-out"
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(handoff), str(out)],
            cwd=ROOT, capture_output=True, text=True, timeout=60,
        )
        assert proc.returncode != 0 and reason in proc.stderr, proc.stderr
        assert not out.exists()

    # Wrong planId is rejected before any render.
    handoff, requests = make_handoff(root / "bad-plan", evidence)
    requests["r3"]["planId"] = "0" * 64
    (handoff / "r3.json").write_text(
        json.dumps(requests["r3"], ensure_ascii=False, indent=2), encoding="utf8"
    )
    out = root / "bad-plan-out"
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), str(handoff), str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode != 0 and "PLAN_MISMATCH" in proc.stderr, proc.stderr
    assert not out.exists()

    # A changed base file is rejected before rendering.
    handoff, _ = make_handoff(root / "bad-base", evidence)
    (handoff / "base.mp4").write_bytes(b"not the r2 base")
    out = root / "bad-base-out"
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), str(handoff), str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode != 0 and "BASE_MISMATCH" in proc.stderr, proc.stderr
    assert not out.exists()

    # Missing version JSON is rejected before rendering.
    handoff, _ = make_handoff(root / "missing", evidence)
    (handoff / "r4.json").unlink()
    out = root / "missing-out"
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), str(handoff), str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode != 0 and "MISSING_R4" in proc.stderr, proc.stderr
    assert not out.exists()

    # Mismatched snapshot caption and references are rejected.
    handoff, requests = make_handoff(root / "bad-ref", evidence)
    requests["r3"]["project"]["caption"]["wordIds"] = ["format", "check", "file", "open"]
    (handoff / "r3.json").write_text(
        json.dumps(requests["r3"], ensure_ascii=False, indent=2), encoding="utf8"
    )
    out = root / "bad-ref-out"
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), str(handoff), str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode != 0 and "CAPTION_ANCHOR_MISMATCH" in proc.stderr, proc.stderr
    assert not out.exists()


def check_handoff(handoff, evidence, root, label):
    out = root / label / "out"
    out.mkdir(parents=True)
    before = digest(handoff / "base.mp4")
    proc, lines = call(handoff, out)
    assert [line.split()[0] for line in lines] == ["r4", "r3", "r2"], lines
    report = json.loads((out / "report.json").read_text(encoding="utf8"))
    requested = {
        rev: json.loads((handoff / f"{rev}.json").read_text(encoding="utf8"))
        for rev in ("r2", "r3", "r4")
    }
    check_report(report, out, requested, before)
    assert digest(handoff / "base.mp4") == before
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("evidence", type=Path)
    parser.add_argument("backend_handoff", type=Path, nargs="?")
    args = parser.parse_args()
    evidence = args.evidence.resolve()
    if not __debug__ or not sys.dont_write_bytecode:
        raise ValueError("Run with -B and assertions enabled")
    check_fingerprints()
    work = Path(tempfile.mkdtemp(prefix="fp-caption-trial-test-"))
    print(work, flush=True)
    # 1. Synthetic contract comparison: base artifact id comes from the base descriptor.
    synthetic, _ = make_handoff(work / "synthetic", evidence)
    report = check_handoff(synthetic, evidence, work / "runs", "synthetic")
    assert report["sourceArtifactId"] == "clean-r2"
    print(
        "synthetic contract",
        report["runs"][0]["sha256"][:12],
        report["runs"][1]["sha256"][:12],
        "glyphMin",
        min(r["minGlyphCoverage"] for r in report["runs"]),
        flush=True,
    )
    # 2. Backend handoff shape: dynamic sourceArtifactId and unique jobIds preserved.
    source_id = "export-0123456789abcdef0123456789abcdef"
    jobs = {"r4": "trial-4f1a", "r3": "trial-3b2c", "r2": "trial-2d3e"}
    backend, _ = make_handoff(work / "backend", evidence, jobs, source_id)
    report = check_handoff(backend, evidence, work / "runs", "backend")
    assert report["sourceArtifactId"] == source_id
    assert [r["jobId"] for r in report["runs"]] == [jobs["r2"], jobs["r3"], jobs["r4"]]
    assert all(r["sourceArtifactId"] == source_id for r in report["runs"])
    for rev in ("r2", "r3", "r4"):
        assert (work / "runs/backend/out" / f"{jobs[rev]}-export.mp4").is_file()
    print("backend handoff", source_id, flush=True)
    # 3. Optional real backend handoff directory, if provided.
    if args.backend_handoff:
        real = check_handoff(args.backend_handoff.resolve(), evidence, work / "runs", "real-backend")
        print("real backend handoff", real["sourceArtifactId"], flush=True)
    # 4. Failure cases keep the output directory untouched.
    check_negative(evidence, work / "negative")
    print("rejected invalid metadata, plan, base, missing version and caption anchor", flush=True)
    print(work, flush=True)


if __name__ == "__main__":
    main()
