"""Independent offline caption trial renderer for E01 single-version backend JSON.

Reads r2/r3/r4 handoff documents plus one clean r2 base video, recomputes each
plan from the supplied snapshot, base, profile, words and references, and
renders in reverse revision order (r4, r3, r2). Synthetic E01 only.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

from captions import Caption, Word, compile_cues, draw, layout, media_check, render
from run import font
from streaming import digest
from test_captions import check_pixels

GENERATION_ORDER = ("r4", "r3", "r2")
REPORT_ORDER = ("r2", "r3", "r4")
PROJECT_ID = "synthetic-E01"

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

BASE_FIXED = {
    "revision": "r2",
    "frames": 275,
    "samples": 528000,
    "sha256": "5ebd663181e13a9334a6beb79c0b07631d7d170f99d94de6495142df3c446f43",
    "pcmSHA256": "97e7584146a75556d8deef152e35cecc256e3dcc3c2ee0a01a5e2c461616ba3e",
}

REFERENCE_KEYS = ("id", "clipId", "transcriptRef", "wordIds", "displayText", "styleRef")
WORD_KEYS = ("id", "transcriptRef", "begin", "end", "text")
RECEIPT_KEYS = (
    "revision",
    "baseVideoRevision",
    "jobId",
    "planId",
    "profileRef",
    "mediaCase",
    "displayText",
    "lines",
    "observedFrames",
    "pcmSHA256",
    "sourceArtifactId",
    "result",
)


class Rejected(Exception):
    pass


def require(condition, code="INVALID_INPUT"):
    if not condition:
        raise Rejected(code)


def same(left, right, code="MISMATCH"):
    require(left == right, code)


def identifier(value):
    return (
        isinstance(value, str)
        and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", value) is not None
        and not value.endswith(".")
        and ".." not in value
    )


def plan_id(binding):
    raw = json.dumps(binding, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf8")).hexdigest()


def configure_font(font_arg=None):
    path = font_arg or os.environ.get("FP_FONT")
    require(path is not None and str(path) != "", "MISSING_FONT")
    path = Path(path).resolve()
    require(path.is_file(), "MISSING_FONT")
    require(digest(path) == PROFILE["fontSHA256"], "FONT_MISMATCH")
    os.environ["FP_FONT"] = str(path)
    return path


def check_words(words):
    require(isinstance(words, list) and len(words) == 12, "INVALID_WORDS")
    result = []
    seen = set()
    for item in words:
        require(isinstance(item, dict) and set(item) == set(WORD_KEYS), "INVALID_WORDS")
        require(
            isinstance(item["id"], str)
            and isinstance(item["transcriptRef"], str)
            and isinstance(item["text"], str)
            and type(item["begin"]) is int
            and type(item["end"]) is int
            and 0 <= item["begin"] < item["end"],
            "INVALID_WORDS",
        )
        require(item["id"] not in seen, "DUPLICATE_WORD")
        seen.add(item["id"])
        result.append(Word(**item))
    return tuple(result)


def check_base(base):
    require(isinstance(base, dict), "INVALID_BASE")
    for key in ("artifactId", "revision", "frames", "samples", "sha256", "pcmSHA256"):
        require(key in base, "INVALID_BASE")
    require(isinstance(base["artifactId"], str) and base["artifactId"], "INVALID_BASE")
    for key, value in BASE_FIXED.items():
        same(base[key], value, "BASE_MISMATCH")
    require(
        re.fullmatch(r"[0-9a-f]{64}", base["sha256"]) is not None
        and re.fullmatch(r"[0-9a-f]{64}", base["pcmSHA256"]) is not None,
        "INVALID_BASE",
    )
    return base


def check_profile(profile):
    require(isinstance(profile, dict), "INVALID_PROFILE")
    require(profile == PROFILE, "PROFILE_MISMATCH")
    return profile


def check_reference(reference):
    require(isinstance(reference, dict), "INVALID_REFERENCE")
    require(set(reference) == set(REFERENCE_KEYS), "INVALID_REFERENCE")
    require(
        all(
            isinstance(reference[k], str) and reference[k]
            for k in ("id", "clipId", "transcriptRef", "displayText", "styleRef")
        ),
        "INVALID_REFERENCE",
    )
    require(
        isinstance(reference["wordIds"], list)
        and reference["wordIds"]
        and all(isinstance(k, str) and k for k in reference["wordIds"]),
        "INVALID_REFERENCE",
    )
    require(reference["styleRef"] == PROFILE["styleRef"], "INVALID_REFERENCE")
    return dict(reference)


def check_references(references):
    require(isinstance(references, list) and len(references) == 9, "INVALID_REFERENCES")
    checked = [check_reference(r) for r in references]
    require(len({r["id"] for r in checked}) == 9, "DUPLICATE_REFERENCE")
    require(any(r["id"] == "pdf" for r in checked), "MISSING_CAPTION")
    return checked


def resolve_references(project, references):
    """Apply the snapshot's single caption override to the supplied references."""
    caption = project.get("caption")
    if caption is None:
        return [dict(r) for r in references]
    require(isinstance(caption, dict), "INVALID_CAPTION")
    require(set(caption) == set(REFERENCE_KEYS), "INVALID_CAPTION")
    checked = check_reference(caption)
    original = next((r for r in references if r["id"] == checked["id"]), None)
    require(original is not None, "UNKNOWN_CAPTION")
    for key in ("clipId", "transcriptRef", "wordIds", "styleRef"):
        same(checked[key], original[key], "CAPTION_ANCHOR_MISMATCH")
    return [checked if r["id"] == checked["id"] else dict(r) for r in references]


def check_project(project, revision):
    require(isinstance(project, dict), "INVALID_PROJECT")
    require(project.get("projectId") == PROJECT_ID, "PROJECT_MISMATCH")
    require(project.get("revision") == revision, "REVISION_MISMATCH")
    require(project.get("schemaVersion") == 1 and project.get("timeUnit") == "us", "INVALID_PROJECT")
    require(isinstance(project.get("clips"), list) and project["clips"], "INVALID_PROJECT")
    require(isinstance(project.get("overlays"), list), "INVALID_PROJECT")
    if revision == "r2":
        require("caption" not in project, "R2_HAS_CAPTION")
    else:
        require(isinstance(project.get("caption"), dict), "MISSING_CAPTION")
    return project


def check_visible_supplied(item, expected):
    require(isinstance(item, dict), "INVALID_VISIBLE")
    for key in ("id", "projectUs", "frames", "lines"):
        require(key in item, "INVALID_VISIBLE")
        same(item[key], expected[key], "PLAN_MISMATCH")


def load_single(path, revision):
    require(path.is_file(), f"MISSING_{revision.upper()}")
    try:
        data = json.loads(path.read_text(encoding="utf8"))
    except (OSError, ValueError) as exc:
        raise Rejected("INVALID_JSON") from exc
    require(isinstance(data, dict), "INVALID_JSON")
    if "schemaVersion" in data:
        require(type(data["schemaVersion"]) is int and data["schemaVersion"] == 1, "INVALID_SCHEMA")
    if "projectId" in data:
        same(data["projectId"], PROJECT_ID, "PROJECT_MISMATCH")
    for key in ("simulated", "reviewOnly"):
        if key in data:
            require(data[key] is True, "SCOPE_MISMATCH")
    if "baseVideo" in data:
        same(data["baseVideo"], "base.mp4", "INVALID_BASE_VIDEO")
    if "revision" in data:
        same(data["revision"], revision, "REVISION_MISMATCH")
    for key in ("project", "base", "profile", "words", "references"):
        require(key in data, f"MISSING_{key.upper()}")
    project = check_project(data["project"], revision)
    base = check_base(data["base"])
    profile = check_profile(data["profile"])
    words_json = data["words"]
    words = check_words(words_json)
    references_input = check_references(data["references"])
    references = resolve_references(project, references_input)
    cues = tuple(Caption(**dict(r, wordIds=tuple(r["wordIds"]))) for r in references)
    try:
        plan = compile_cues(project, words, cues)
    except ValueError as exc:
        raise Rejected(str(exc)) from exc
    plan_references = [dict(r, wordIds=list(r["wordIds"])) for r in plan["references"]]
    same(plan_references, references, "COMPILED_REFERENCES_MISMATCH")
    plan_visible = [
        {k: c[k] for k in ("id", "projectUs", "frames", "lines")}
        for c in plan["visible"]
    ]
    binding = {
        "project": project,
        "base": base,
        "profile": profile,
        "words": words_json,
        "references": references,
        "visible": plan_visible,
    }
    computed_plan_id = plan_id(binding)
    if "planId" in data:
        require(isinstance(data["planId"], str), "INVALID_PLAN_ID")
        same(data["planId"], computed_plan_id, "PLAN_MISMATCH")
    if "visible" in data:
        require(
            isinstance(data["visible"], list) and len(data["visible"]) == len(plan_visible),
            "PLAN_MISMATCH",
        )
        for supplied, expected in zip(data["visible"], plan_visible, strict=True):
            check_visible_supplied(supplied, expected)
    if "displayText" in data:
        pdf = next(r for r in references if r["id"] == "pdf")
        same(data["displayText"], pdf["displayText"], "PLAN_MISMATCH")
    lines_map = {c["id"]: c["lines"] for c in plan_visible}
    if "lines" in data:
        same(data["lines"], lines_map, "PLAN_MISMATCH")
    frames_map = {c["id"]: c["frames"] for c in plan_visible}
    if "observedFrames" in data:
        same(data["observedFrames"], frames_map, "PLAN_MISMATCH")
    if "pcmSHA256" in data:
        same(data["pcmSHA256"], base["pcmSHA256"], "AUDIO_MISMATCH")
    if "profileRef" in data:
        same(data["profileRef"], PROFILE["profileRef"], "PROFILE_MISMATCH")
    if "baseVideoRevision" in data:
        same(data["baseVideoRevision"], "r2", "BASE_REVISION")
    job_id = data.get("jobId", "trial-" + revision)
    require(identifier(job_id), "INVALID_JOB_ID")
    source_id = data.get("sourceArtifactId", base["artifactId"])
    require(isinstance(source_id, str) and source_id, "INVALID_SOURCE_ARTIFACT_ID")
    return {
        "data": data,
        "revision": revision,
        "project": project,
        "base": base,
        "profile": profile,
        "words": words,
        "words_json": words_json,
        "references": references,
        "cues": cues,
        "plan": plan,
        "visible": plan_visible,
        "lines": lines_map,
        "frames": frames_map,
        "binding": binding,
        "planId": computed_plan_id,
        "jobId": job_id,
        "sourceArtifactId": source_id,
    }


def cross_validate(requests):
    r2, r3, r4 = (requests[rev] for rev in REPORT_ORDER)
    require(
        r2["sourceArtifactId"] == r3["sourceArtifactId"] == r4["sourceArtifactId"],
        "BASE_ID_MISMATCH",
    )
    require(r2["base"] == r3["base"] == r4["base"], "BASE_MISMATCH")
    require(r2["profile"] == r3["profile"] == r4["profile"], "PROFILE_MISMATCH")
    require(r2["words_json"] == r3["words_json"] == r4["words_json"], "WORDS_MISMATCH")
    base_project = {
        k: v for k, v in r2["project"].items() if k not in ("revision", "caption")
    }
    for req in (r3, r4):
        comparable = {
            k: v for k, v in req["project"].items() if k not in ("revision", "caption")
        }
        same(comparable, base_project, "SNAPSHOT_MISMATCH")
    caption_a, caption_b = r3["project"]["caption"], r4["project"]["caption"]
    for key in ("id", "clipId", "transcriptRef", "wordIds", "styleRef"):
        same(caption_a[key], caption_b[key], "CAPTION_MISMATCH")
    require(caption_a["displayText"] != caption_b["displayText"], "CAPTION_UNCORRECTED")
    pdf2 = next(r for r in r2["references"] if r["id"] == "pdf")
    pdf3 = next(r for r in r3["references"] if r["id"] == "pdf")
    pdf4 = next(r for r in r4["references"] if r["id"] == "pdf")
    require(pdf2["displayText"] == pdf4["displayText"] == caption_b["displayText"], "UNDO_TEXT_MISMATCH")
    require(pdf3["displayText"] == caption_a["displayText"], "CORRECTION_TEXT_MISMATCH")
    require(pdf2["displayText"] != pdf3["displayText"], "CORRECTION_TEXT_MISMATCH")
    for key in ("id", "clipId", "transcriptRef", "wordIds", "styleRef"):
        same(pdf2[key], pdf3[key], "CAPTION_MISMATCH")
        same(pdf2[key], pdf4[key], "CAPTION_MISMATCH")
    for rev in REPORT_ORDER:
        req = requests[rev]
        for other in REPORT_ORDER:
            if other == rev:
                continue
            require(req["jobId"] != requests[other]["jobId"], "DUPLICATE_JOB_ID")
            require(req["planId"] != requests[other]["planId"], "DUPLICATE_PLAN_ID")
    require(r2["visible"] == r4["visible"], "UNDO_PLAN_MISMATCH")
    for rev in REPORT_ORDER:
        require(
            {c["id"]: c["frames"] for c in requests[rev]["visible"]}
            == {c["id"]: c["frames"] for c in r2["visible"]},
            "FRAMES_MISMATCH",
        )
    old_mask = draw(layout(pdf2["displayText"]))[1]
    new_mask = draw(layout(pdf3["displayText"]))[1]
    changed = old_mask ^ new_mask
    require(changed.any(), "NO_PIXEL_DIFFERENCE")
    return {
        "pdfOld": pdf2["displayText"],
        "pdfNew": pdf3["displayText"],
        "oldMask": old_mask,
        "newMask": new_mask,
        "changed": changed,
    }


def glyph_coverage(gray, lines, observed):
    """Measure every non-space glyph's stroke coverage on every expected frame."""
    face = font(15)
    entries = []
    for key, (start, stop) in observed.items():
        rows = lines[key]
        mask = draw(rows)[1]
        for line_no, line in enumerate(rows):
            y = (2, 21)[line_no] if len(rows) == 2 else 11
            left = 160 - face.getlength(line) / 2
            edges = [round(left + face.getlength(line[:i])) for i in range(len(line) + 1)]
            for i, char in enumerate(line):
                if char.isspace():
                    continue
                x0, x1 = edges[i : i + 2]
                target = mask[y : y + 17, x0:x1]
                require(target.any(), "EMPTY_GLYPH_TEMPLATE")
                visible = gray[start:stop, y : y + 17, x0:x1][:, target] > 128
                hits = visible.sum(axis=1)
                index = int(hits.argmin())
                score = float(hits[index] / target.sum())
                entries.append(
                    {
                        "id": key,
                        "line": line_no,
                        "offset": i,
                        "glyph": char,
                        "frame": start + index,
                        "matched": int(hits[index]),
                        "expected": int(target.sum()),
                        "minCoverage": score,
                    }
                )
    require(entries, "NO_GLYPHS")
    weakest_entry = min(entries, key=lambda item: item["minCoverage"])
    weakest = {
        k: weakest_entry[k]
        for k in ("id", "line", "offset", "glyph", "frame", "matched", "expected")
    }
    return {
        "glyphCount": len(entries),
        "minGlyphCoverage": weakest_entry["minCoverage"],
        "weakest": weakest,
        "glyphs": entries,
    }


def inspect_output(media_file, request, base, masks):
    gray, pcm = media_check(media_file, base["frames"])
    require(pcm == base["pcmSHA256"], "AUDIO_MISMATCH")
    expected = {c["id"]: tuple(c["frames"]) for c in request["visible"]}
    try:
        observed, score = check_pixels(gray, expected, request["cues"])
    except (AssertionError, ValueError) as exc:
        raise Rejected("PIXEL_MISMATCH") from exc
    observed_lists = {k: [a, b] for k, (a, b) in observed.items()}
    require(observed_lists == request["frames"], "FRAME_MISMATCH")
    glyphs = glyph_coverage(gray, request["lines"], observed)
    require(glyphs["minGlyphCoverage"] >= 0.90, f"GLYPH_MISMATCH:{glyphs['weakest']}")
    start, stop = expected["pdf"]
    changed = masks["changed"]
    old_mask, new_mask = masks["oldMask"], masks["newMask"]

    def changed_match(target):
        pixels = gray[start:stop, changed] > 128
        return float((pixels == target[changed]).mean(axis=1).min())

    old_match = changed_match(old_mask)
    new_match = changed_match(new_mask)
    is_corrected = request["revision"] == "r3"
    own_match = new_match if is_corrected else old_match
    other_match = old_match if is_corrected else new_match
    require(own_match >= 0.90, "CORRECTION_MISMATCH")
    require(other_match < 0.90, "CORRECTION_MISMATCH")
    pdf = next(r for r in request["references"] if r["id"] == "pdf")
    actual = digest(media_file)
    media_case = request["data"].get("mediaCase")
    expected_case = "r2-corrected" if is_corrected else "r2-regular"
    if media_case is not None:
        same(media_case, expected_case, "MEDIA_CASE_MISMATCH")
    return {
        "revision": request["revision"],
        "jobId": request["jobId"],
        "planId": request["planId"],
        "sourceArtifactId": request["sourceArtifactId"],
        "baseVideoRevision": "r2",
        "profileRef": PROFILE["profileRef"],
        "mediaCase": media_case or expected_case,
        "displayText": pdf["displayText"],
        "lines": request["lines"],
        "expectedFrames": request["frames"],
        "observedFrames": observed_lists,
        "pcmSHA256": pcm,
        "frames": base["frames"],
        "samples": base["samples"],
        "sha256": actual,
        "file": media_file.name,
        "minIoU": score,
        "changedPixels": int(changed.sum()),
        "changedPixelsMatch": own_match,
        "oldChangedPixelsMatch": old_match,
        "newChangedPixelsMatch": new_match,
        "glyphCount": glyphs["glyphCount"],
        "minGlyphCoverage": glyphs["minGlyphCoverage"],
        "weakest": glyphs["weakest"],
        "glyphs": glyphs["glyphs"],
        "binding": request["binding"],
    }


def build_receipt(request, result):
    """Build the standalone offline receipt accepted by backend trial.verify."""
    revision = request["revision"]
    job_id = request["jobId"]
    checksum = result["sha256"]
    receipt = {
        "revision": revision,
        "baseVideoRevision": "r2",
        "jobId": job_id,
        "planId": request["planId"],
        "profileRef": PROFILE["profileRef"],
        "mediaCase": result["mediaCase"],
        "displayText": result["displayText"],
        "lines": result["lines"],
        "observedFrames": result["observedFrames"],
        "pcmSHA256": result["pcmSHA256"],
        "sourceArtifactId": request["sourceArtifactId"],
        "result": {
            "jobId": job_id,
            "revision": revision,
            "baseRevision": revision,
            "planId": request["planId"],
            "profileRef": PROFILE["profileRef"],
            "seq": 1,
            "state": "succeeded",
            "stage": "verify",
            "artifactId": job_id,
            "sha256": checksum,
        },
        "download": {
            "artifactId": job_id,
            "X-Revision": revision,
            "ETag": '"' + checksum + '"',
            "sha256": checksum,
        },
    }
    require(tuple(k for k in receipt if k != "download") == RECEIPT_KEYS, "INVALID_RECEIPT")
    return receipt


def run(handoff, out, base_path=None, font_arg=None):
    handoff = Path(handoff).resolve()
    out = Path(out).resolve()
    require(handoff.is_dir(), "MISSING_HANDOFF")
    require(
        not out.exists() or (out.is_dir() and not any(out.iterdir())),
        "OUTPUT_NOT_EMPTY",
    )
    configure_font(font_arg)
    requests = {rev: load_single(handoff / f"{rev}.json", rev) for rev in REPORT_ORDER}
    masks = cross_validate(requests)
    base_source = Path(base_path).resolve() if base_path else handoff / "base.mp4"
    require(base_source.is_file(), "MISSING_BASE")
    base_before = digest(base_source)
    base_desc = requests["r2"]["base"]
    require(base_before == base_desc["sha256"], "BASE_MISMATCH")
    _, base_pcm = media_check(base_source, base_desc["frames"])
    require(base_pcm == base_desc["pcmSHA256"], "BASE_AUDIO_MISMATCH")
    out.mkdir(parents=True, exist_ok=True)
    results = {}
    for revision in GENERATION_ORDER:
        request = requests[revision]
        media_file = render(base_source, out, request["jobId"], PROFILE["mode"], request["plan"])
        result = inspect_output(media_file, request, base_desc, masks)
        results[revision] = result
        print(
            revision,
            result["sha256"],
            "IoU={minIoU:.4f} old={oldChangedPixelsMatch:.4f} "
            "new={newChangedPixelsMatch:.4f} coverage={minGlyphCoverage:.4f}".format(**result),
            flush=True,
        )
    require(digest(base_source) == base_before == base_desc["sha256"], "BASE_CHANGED")
    require(results["r4"]["sha256"] == results["r2"]["sha256"], "UNDO_MISMATCH")
    require(results["r3"]["sha256"] != results["r2"]["sha256"], "CORRECTION_MISMATCH")
    for result in results.values():
        require(result["pcmSHA256"] == base_desc["pcmSHA256"], "AUDIO_MISMATCH")
        require(result["observedFrames"] == result["expectedFrames"], "FRAME_MISMATCH")
    source_id = requests["r2"]["sourceArtifactId"]
    report = {
        "projectId": PROJECT_ID,
        "simulated": True,
        "reviewOnly": True,
        "generated": list(GENERATION_ORDER),
        "base": base_desc,
        "sourceArtifactId": source_id,
        "baseFile": {
            "sha256": base_before,
            "pcmSHA256": base_pcm,
            "frames": base_desc["frames"],
            "samples": base_desc["samples"],
        },
        "profile": PROFILE,
        "fontSHA256": PROFILE["fontSHA256"],
        "runs": [results[rev] for rev in REPORT_ORDER],
        "checks": {
            "correction": {
                "from": "r2",
                "to": "r3",
                "oldText": masks["pdfOld"],
                "newText": masks["pdfNew"],
                "changedPixels": int(masks["changed"].sum()),
                "newMatch": results["r3"]["newChangedPixelsMatch"],
                "oldMatch": results["r3"]["oldChangedPixelsMatch"],
            },
            "undo": {
                "from": "r3",
                "to": "r4",
                "restoredText": results["r4"]["displayText"],
                "matchesR2Sha256": results["r4"]["sha256"] == results["r2"]["sha256"],
            },
            "framesMatchPlan": all(
                result["observedFrames"] == result["expectedFrames"]
                for result in results.values()
            ),
            "audioMatchesBase": all(
                result["pcmSHA256"] == base_desc["pcmSHA256"]
                for result in results.values()
            ),
            "basePreserved": digest(base_source) == base_before,
            "planIdsDistinct": len({results[rev]["planId"] for rev in REPORT_ORDER}) == 3,
        },
    }
    for rev in REPORT_ORDER:
        receipt = build_receipt(requests[rev], results[rev])
        (out / f"{rev}-receipt.json").write_text(
            json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )
    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
    )
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "handoff",
        type=Path,
        help="directory with backend single-version r2.json, r3.json, r4.json and base.mp4",
    )
    parser.add_argument(
        "out",
        type=Path,
        nargs="?",
        help="new or empty output directory; defaults to a fresh system temporary directory",
    )
    parser.add_argument("--base", type=Path, help="clean r2 base video (default handoff/base.mp4)")
    parser.add_argument("--font", type=Path, help="font path (default FP_FONT)")
    args = parser.parse_args(argv)
    out = args.out or Path(tempfile.mkdtemp(prefix="fp-caption-trial-"))
    print(out.resolve(), flush=True)
    try:
        run(args.handoff, out, args.base, args.font)
    except Rejected as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
