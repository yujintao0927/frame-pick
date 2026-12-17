"""Negative and regression checks for verify_caption_handoff using local samples.

Uses the existing 37eabea E01 sample outputs and base video. The fixture copies
those bytes unchanged; only metadata is assembled in the media-engine report
shape. The verifier under test never renders or rewrites a tested file.
"""
import argparse
from copy import deepcopy
from dataclasses import asdict
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

from caption_trial_checks import binding_for
from verify_caption_handoff import check_request, load_media, verify
from verify_caption_trial import inspect_video, load_fixtures

ROOT = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8")


def mutate(path, change):
    data = read(path)
    change(data)
    write(path, data)


def base_request(rev, row, project, binding, trial, captions, source, job_id):
    return {
        "schemaVersion": 1, "projectId": "synthetic-E01", "simulated": True,
        "reviewOnly": True, "jobId": job_id, "revision": rev,
        "baseVideoRevision": "r2", "sourceArtifactId": source,
        "planId": row["planId"], "profileRef": trial["profile"]["profileRef"],
        "mediaCase": row["mediaCase"], "displayText": row["displayText"],
        "lines": deepcopy(row["lines"]), "observedFrames": deepcopy(row["observedFrames"]),
        "pcmSHA256": row["pcmSHA256"], "project": deepcopy(project),
        "base": deepcopy(trial["base"]), "profile": deepcopy(trial["profile"]),
        "words": deepcopy(captions["words"]),
        "references": deepcopy(binding["references"]),
        "visible": deepcopy(binding["visible"]), "baseVideo": "base.mp4",
    }


def build_fixture(media_dir, samples_dir, base_video, registration_dir, font,
                  fixture, e01, captions, history, trial):
    media, digest = load_media(media_dir, font)
    requests, bindings, rows = {}, {}, {}
    fixture.mkdir()
    handoff, output = fixture / "handoff", fixture / "output"
    handoff.mkdir()
    output.mkdir()
    shutil.copyfile(base_video, handoff / "base.mp4")
    base_sha = digest(handoff / "base.mp4")
    _, base_pcm = media.media_check(handoff / "base.mp4", trial["base"]["frames"])

    if registration_dir is not None:
        registration = Path(registration_dir).resolve()
        source = read(registration / "r2.json")["job"]["artifactId"]
    else:
        source = "export-" + "1" * 32
        registration = fixture / "registration"
        registration.mkdir()
        write(registration / "r2.json", {
            "job": {"jobId": source, "baseRevision": "r2", "revision": "r2",
                    "seq": 1, "state": "succeeded", "stage": "verify",
                    "artifactId": source, "sha256": base_sha},
            "project": deepcopy(e01["editedProject"]),
        })
        durations = {item["sourceId"]: item["durationUs"] for item in e01["imports"]}
        bindings_fixture = [
            dict(sourceId=clip["id"], assetId=f"{i:032x}", digestRef=f"{i:064x}",
                 durationUs=durations[clip["id"]], permissionVersion=1, verificationEpoch=1)
            for i, clip in enumerate(e01["editedProject"]["clips"], 1)
        ]
        write(registration / "r2-receipt.json", {
            "bindings": bindings_fixture,
            "current": [dict(item, canRead=True, canRender=True, verification=dict(
                assetId=item["assetId"], state="succeeded", stage="verify", usable=True))
                for item in sorted(bindings_fixture, key=lambda ref: ref["sourceId"])],
            "jobId": source, "epoch": 1, "revision": "r2", "planId": "1" * 32,
            "sha256": base_sha,
            "renderResult": {"jobId": source, "epoch": 1, "stage": "render", "warnings": [],
                             "assetIds": [item["assetId"] for item in bindings_fixture],
                             "type": "result", "engineVersion": "synthetic-2",
                             "durationUs": 11000000, "outputRef": "video.mp4",
                             "digestRef": base_sha},
            "verifyResult": {"jobId": source, "epoch": 1, "stage": "verify",
                             "type": "result", "assetIds": ["rendered"], "warnings": [],
                             "engineVersion": "synthetic-2", "durationUs": 11000000,
                             "frames": 275, "samples": 528000, "digestRef": base_sha},
        })

    for rev in ("r2", "r3", "r4"):
        row = next(r for r in trial["runs"] if r["revision"] == rev)
        project = e01["editedProject"] if rev == "r2" else history[rev]
        binding = binding_for(trial, row, project, captions)
        job_id = f"trial-{rev}-{source}"
        request = base_request(rev, row, project, binding, trial, captions, source, job_id)
        check_request(media, media.simulate(), rev, request, e01, captions, history, trial)
        requests[rev], bindings[rev] = request, binding
        write(handoff / (rev + ".json"), request)
        sample = samples_dir / f"trial-{rev}-export.mp4"
        target = output / (job_id + "-export.mp4")
        shutil.copyfile(sample, target)
        metrics = inspect_video(media, target, binding, request, trial, detail=True)
        rows[rev] = {
            "revision": rev, "jobId": job_id, "planId": row["planId"],
            "sourceArtifactId": source, "baseVideoRevision": "r2",
            "profileRef": trial["profile"]["profileRef"], "mediaCase": row["mediaCase"],
            "displayText": row["displayText"], "lines": deepcopy(row["lines"]),
            "expectedFrames": deepcopy(row["observedFrames"]),
            "observedFrames": {k: list(v) for k, v in metrics["observedFrames"].items()},
            "pcmSHA256": metrics["pcmSHA256"], "frames": trial["base"]["frames"],
            "samples": trial["base"]["samples"], "sha256": digest(target),
            "file": target.name, "minIoU": metrics["minIoU"],
            "changedPixels": metrics["changedPixels"],
            "changedPixelsMatch": metrics["changedPixelsMatch"],
            "oldChangedPixelsMatch": metrics["oldChangedPixelsMatch"],
            "newChangedPixelsMatch": metrics["newChangedPixelsMatch"],
            "glyphCount": metrics["glyphCount"],
            "minGlyphCoverage": metrics["minGlyphCoverage"],
            "weakest": metrics["weakest"], "glyphs": metrics["glyphs"],
            "binding": binding,
        }

    report = {
        "projectId": "synthetic-E01", "simulated": True, "reviewOnly": True,
        "generated": ["r4", "r3", "r2"], "base": deepcopy(trial["base"]),
        "sourceArtifactId": source,
        "baseFile": {"sha256": base_sha, "pcmSHA256": base_pcm,
                     "frames": trial["base"]["frames"], "samples": trial["base"]["samples"]},
        "profile": deepcopy(trial["profile"]),
        "fontSHA256": trial["profile"]["fontSHA256"],
        "runs": [rows[rev] for rev in ("r2", "r3", "r4")],
        "checks": {
            "correction": {
                "from": "r2", "to": "r3",
                "oldText": requests["r2"]["displayText"],
                "newText": requests["r3"]["displayText"],
                "changedPixels": rows["r3"]["changedPixels"],
                "newMatch": rows["r3"]["newChangedPixelsMatch"],
                "oldMatch": rows["r3"]["oldChangedPixelsMatch"],
            },
            "undo": {
                "from": "r3", "to": "r4", "restoredText": requests["r4"]["displayText"],
                "matchesR2Sha256": rows["r4"]["sha256"] == rows["r2"]["sha256"],
            },
            "framesMatchPlan": True, "audioMatchesBase": True,
            "basePreserved": True, "planIdsDistinct": True,
        },
    }
    write(output / "report.json", report)
    return dict(source=source, registration=registration, requests=requests,
                bindings=bindings, base_sha=base_sha, base_pcm=base_pcm)


def snapshot_files(folder):
    from hashlib import sha256
    return {str(p.relative_to(folder)): sha256(p.read_bytes()).hexdigest()
            for p in sorted(folder.rglob("*")) if p.is_file()}


def run_tests(args):
    media_dir = args.media.resolve()
    samples = args.samples.resolve()
    base_video = args.base.resolve()
    for name in ("trial-r2-export.mp4", "trial-r3-export.mp4",
                 "trial-r4-export.mp4", "fault-no-stop-export.mp4"):
        if not (samples / name).is_file():
            raise SystemExit(f"missing sample: {samples / name}")
    media, digest = load_media(media_dir, args.font)
    e01, captions, history, trial = load_fixtures()

    with tempfile.TemporaryDirectory(prefix="fp-handoff-test-") as work:
        root = Path(work)
        fixture = root / "fixture"
        context = build_fixture(media_dir, samples, base_video, args.registration,
                                args.font, fixture, e01, captions, history, trial)
        handoff, output = fixture / "handoff", fixture / "output"
        registration = context["registration"]
        before = snapshot_files(fixture)
        summary = verify(media_dir, handoff, output, registration=registration,
                         font=args.font)
        if summary["registration"] != "verified":
            raise AssertionError("registration was not verified")
        if [r["revision"] for r in summary["runs"]] != ["r2", "r3", "r4"]:
            raise AssertionError("run order")
        if snapshot_files(fixture) != before:
            raise AssertionError("read-only verifier changed fixture files")
        print("read-only: 1 positive accepted, fixture unchanged")

        fault = samples / "fault-no-stop-export.mp4"
        try:
            inspect_video(media, fault, context["bindings"]["r3"],
                          context["requests"]["r3"], trial, detail=True)
        except ValueError as exc:
            if "glyph" not in str(exc) or "。" not in str(exc):
                raise AssertionError(f"unexpected fault reason: {exc}") from exc
            print("fault pixels: rejected missing full stop:", exc)
        else:
            raise AssertionError("missing full stop was accepted")

        cases = []

        def case(name):
            def register(fn):
                cases.append((name, fn))
                return fn
            return register

        @case("request_r3_plan_id")
        def _(path):
            mutate(path / "handoff/r3.json",
                   lambda d: d.update(planId=read(path / "handoff/r2.json")["planId"]))

        @case("request_r3_snapshot")
        def _(path):
            mutate(path / "handoff/r3.json",
                   lambda d: d.update(project=deepcopy(history["r4"])))

        @case("request_r4_source_id")
        def _(path):
            mutate(path / "handoff/r4.json", lambda d: d.update(sourceArtifactId="other-source"))

        @case("request_duplicate_job")
        def _(path):
            job = read(path / "handoff/r3.json")["jobId"]
            mutate(path / "handoff/r2.json", lambda d: d.update(jobId=job))

        @case("request_duplicate_plan")
        def _(path):
            plan = read(path / "handoff/r2.json")["planId"]
            mutate(path / "handoff/r4.json", lambda d: d.update(planId=plan))

        @case("request_base_sha")
        def _(path):
            mutate(path / "handoff/r3.json", lambda d: d["base"].update(sha256="0" * 64))

        @case("request_profile_crf")
        def _(path):
            mutate(path / "handoff/r3.json", lambda d: d["profile"].update(crf=20))

        @case("request_binding_text")
        def _(path):
            mutate(path / "handoff/r3.json",
                   lambda d: d["lines"]["pdf"].__setitem__(1, "是否能打开"))

        @case("request_observed_frames")
        def _(path):
            mutate(path / "handoff/r4.json",
                   lambda d: d["observedFrames"]["pdf"].__setitem__(0, 178))

        @case("request_pcm")
        def _(path):
            mutate(path / "handoff/r2.json", lambda d: d.update(pcmSHA256="0" * 64))

        @case("request_missing_key")
        def _(path):
            mutate(path / "handoff/r2.json", lambda d: d.pop("baseVideo"))

        @case("receipt_r4_job_mix")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["runs"][2].update(jobId=d["runs"][0]["jobId"]))

        @case("receipt_r4_plan_mix")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["runs"][2].update(planId=d["runs"][0]["planId"]))

        @case("receipt_r4_file_mix")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["runs"][2].update(file=d["runs"][0]["file"]))

        @case("receipt_swap_r2_r4")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d.update(runs=[d["runs"][2], d["runs"][1], d["runs"][0]]))

        @case("receipt_missing_run")
        def _(path):
            mutate(path / "output/report.json", lambda d: d["runs"].pop())

        @case("receipt_r3_lines")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["runs"][1]["lines"]["pdf"].__setitem__(1, "是否能打开"))

        @case("receipt_r3_frames")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["runs"][1]["observedFrames"]["pdf"].__setitem__(1, 222))

        @case("receipt_r4_expected")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["runs"][2]["expectedFrames"].update(end=[228, 274]))

        @case("receipt_r3_pcm")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["runs"][1].update(pcmSHA256="0" * 64))

        @case("receipt_r3_digest")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["runs"][1].update(sha256=d["runs"][0]["sha256"]))

        @case("receipt_r3_metrics")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["runs"][1].update(minGlyphCoverage=1.0))

        @case("receipt_r3_weakest")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["runs"][1]["weakest"].update(matched=0))

        @case("receipt_r3_glyph_detail")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["runs"][1]["glyphs"][0].update(minCoverage=0.0))

        @case("receipt_r2_base_revision")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["runs"][0].update(baseVideoRevision="r3"))

        @case("receipt_r2_source")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["runs"][0].update(sourceArtifactId="other-source"))

        @case("receipt_r3_binding")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: next(r for r in d["runs"][1]["binding"]["references"]
                                  if r["id"] == "pdf").update(displayText="第三步，复查 PDF 文牛是否能打开。"))

        @case("receipt_checks_undo")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["checks"]["undo"].update(matchesR2Sha256=False))

        @case("receipt_checks_correction")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["checks"]["correction"].update(newMatch=0.0))

        @case("receipt_base_file")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["baseFile"].update(frames=274))

        @case("receipt_top_source")
        def _(path):
            mutate(path / "output/report.json", lambda d: d.update(sourceArtifactId="other-source"))

        @case("receipt_top_font")
        def _(path):
            mutate(path / "output/report.json", lambda d: d.update(fontSHA256="0" * 64))

        @case("receipt_result_bad")
        def _(path):
            mutate(path / "output/report.json",
                   lambda d: d["runs"][1].update(result={
                       "jobId": d["runs"][0]["jobId"], "revision": "r3",
                       "baseRevision": "r3", "planId": d["runs"][1]["planId"],
                       "profileRef": d["runs"][1]["profileRef"], "seq": 1,
                       "state": "succeeded", "stage": "verify",
                       "artifactId": d["runs"][0]["jobId"], "sha256": d["runs"][1]["sha256"]}))

        @case("output_missing_file")
        def _(path):
            (path / "output" / read(path / "output/report.json")["runs"][1]["file"]).unlink()

        @case("output_fault_no_stop")
        def _(path):
            report_path = path / "output/report.json"
            report = read(report_path)
            target = path / "output" / report["runs"][1]["file"]
            shutil.copyfile(fault, target)
            report["runs"][1]["sha256"] = digest(target)
            write(report_path, report)

        @case("base_corrupt")
        def _(path):
            base = path / "handoff/base.mp4"
            base.write_bytes(base.read_bytes()[:1000])

        @case("registration_job")
        def _(path):
            mutate(path / "registration/r2.json",
                   lambda d: d["job"].update(artifactId="other-source"))

        @case("registration_sha")
        def _(path):
            mutate(path / "registration/r2-receipt.json",
                   lambda d: d.update(sha256="0" * 64))

        accepted, rejected = 0, []
        for index, (name, change) in enumerate(cases):
            case_dir = root / f"case-{index:02d}"
            shutil.copytree(fixture, case_dir)
            local = case_dir / "registration"
            if not local.is_dir():
                shutil.copytree(registration, local)
            change(case_dir)
            reg = local if local.is_dir() else None
            try:
                result = verify(media_dir, case_dir / "handoff", case_dir / "output",
                                registration=reg, font=args.font)
            except (ValueError, AssertionError) as exc:
                message = str(exc)
                if name == "output_fault_no_stop" and ("glyph" not in message or "。" not in message):
                    raise AssertionError(f"{name}: expected glyph reason, got {message}") from exc
                rejected.append((name, message))
            else:
                raise AssertionError(f"{name}: unexpectedly accepted: {result}")
        print(f"read-only handoff: 1 positive accepted, {len(rejected)} negative rejected as expected")
        for name, message in rejected:
            print(f"  {name}: {message}")
        return len(rejected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path, help="trusted 37eabea experiments/media-engine directory")
    parser.add_argument("samples", type=Path,
                        help="existing verify_caption_trial output directory with 4 MP4s")
    parser.add_argument("base", type=Path, help="existing un-captioned r2 base video")
    parser.add_argument("--registration", type=Path,
                        help="existing backend ordinary evidence directory with r2.json/r2-receipt.json")
    parser.add_argument("--font", type=Path, help="font path (default FP_FONT)")
    args = parser.parse_args()
    count = run_tests(args)
    print(f"passed: {count} negative cases")
