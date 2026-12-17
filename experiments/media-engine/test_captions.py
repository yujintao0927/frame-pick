"""FP04: inspect simulated captions in decoded E01 review files. No speech or ASR."""

import argparse
import json
import tempfile
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
from captions import (
    CORRECT,
    CROSS_CUES,
    CUES,
    compile_cues,
    correct,
    draw,
    layout,
    media_check,
    render,
    simulate,
)
from streaming import digest

# Independent frame boundaries [start,stop), including non-frame-aligned cues.
R1 = {
    "why": (2, 13),
    "sent": (15, 25),
    "cv": (25, 35),
    "reply": (38, 50),
    "job": (50, 83),
    "work": (103, 140),
    "team": (160, 195),
    "pdf": (204, 248),
    "end": (253, 300),
}
R2 = {k: (a - 25, b - 25) for k, (a, b) in R1.items() if a >= 25}


def check_pixels(gray, expected, cues):
    """Compare decoded glyphs against the intended words, including all off frames."""
    targets = {c.id: draw(layout(c.displayText))[1] for c in cues}
    actual = gray > 128
    assert not actual[:, :, :77].any() and not actual[:, :, 243:].any()
    assert not actual[:, :2].any() and not actual[:, 38:].any()
    # Classify all frames without consulting planned times. Include orphan templates.
    observed = {}
    covered = np.zeros(len(gray), dtype=bool)
    minimum = 1.0
    for key, mask in targets.items():
        score = (actual & mask).sum(axis=(1, 2)) / (actual | mask).sum(axis=(1, 2))
        hits = np.flatnonzero(score >= 0.90)
        if len(hits):
            assert not covered[hits].any() and hits[-1] - hits[0] + 1 == len(hits)
            covered[hits] = True
            observed[key] = (int(hits[0]), int(hits[-1]) + 1)
            minimum = min(minimum, float(score[hits].min()))
    assert np.array_equal(actual.any(axis=(1, 2)), covered)
    assert observed == expected, (observed, expected)
    lo, hi = expected["pdf"]
    assert actual[lo:hi, 2:19].any(axis=(1, 2)).all()
    assert actual[lo:hi, 21:38].any(axis=(1, 2)).all()
    return observed, minimum


def run(evidence, out):
    if not __debug__:
        raise ValueError("Assertions required")
    assert layout(CORRECT) == ["第三步，复查 PDF 文件", "是否能打开。"]
    for value in ("A" * 90, "字幕" * 40):
        try:
            layout(value)
        except ValueError as e:
            assert str(e) == "TEXT_OVERFLOW"
        else:
            raise AssertionError("overflow was accepted")
    fixed = correct(CUES, "pdf", CORRECT)
    old = next(c for c in CUES if c.id == "pdf")
    new = next(c for c in fixed if c.id == "pdf")
    assert new != old and replace(new, displayText=old.displayText) == old
    assert layout(old.displayText) == ["第三步，复查 PDF 文牛", "是否能打开。"]
    original_mask = draw(layout(old.displayText))[1]
    corrected_mask = draw(layout(CORRECT))[1]
    changed = original_mask ^ corrected_mask
    assert changed.sum() >= 10
    evidence_log = {"simulated": True, "baselines": {}, "cases": {}}
    for revision, bounds in [("r1", R1), ("r2", R2)]:
        folder = evidence / revision
        base = folder / "render/video.mp4"
        before = digest(base)
        project = json.loads((folder / "project.json").read_text(encoding="utf8"))
        assert (
            project["revision"] == revision and project["projectId"] == "synthetic-E01"
        )
        try:
            compile_cues(project, simulate(cross=True), CUES)
        except ValueError as exc:
            assert str(exc) == "TRANSCRIPT_MISMATCH"
        else:
            raise AssertionError("mismatched transcript version accepted")
        size = 300 if revision == "r1" else 275
        _, pcm = media_check(base, size)
        evidence_log["baselines"][revision] = {
            "sha256": before,
            "pcmSHA256": pcm,
            "samples": size * 1920,
        }
        for variant in (
            ["regular", "cross"]
            if revision == "r1"
            else ["regular", "cross", "corrected"]
        ):
            key = f"{revision}-{variant}"
            expected = bounds.copy()
            if variant == "cross":
                if revision == "r1":
                    expected.update(sent=(15, 28), cv=(28, 35))
                else:
                    expected["cv"] = (3, 10)
            words = simulate(cross=variant == "cross")
            cues = {"regular": CUES, "cross": CROSS_CUES, "corrected": fixed}[variant]
            plan = compile_cues(project, words, cues)
            projected = {p["wordId"]: p["projectUs"] for p in plan["wordProjections"]}
            shift = 0 if revision == "r1" else 1000000
            assert projected["file"] == (8930000 - shift, 9200000 - shift)
            if revision == "r2":
                assert projected["sent"] is None and projected["why"] is None
                assert projected["cv"] == (
                    (120000 if variant == "cross" else 0),
                    400000,
                )
            assert {c["id"]: tuple(c["frames"]) for c in plan["visible"]} == expected
            assert plan["orphanIds"] == (["why", "sent"] if revision == "r2" else [])
            assert plan["cutWords"] == (["sent"] if key == "r2-cross" else [])
            evidence_log["cases"][key] = {
                "words": [asdict(w) for w in words],
                "plan": plan,
            }
            for profile in ("preview", "export"):
                file = render(base, out, key, profile, plan)
                pixels, audio = media_check(file, size)
                assert pcm == audio
                observed, score = check_pixels(pixels, expected, cues)
                a, b = expected["pdf"]
                glyphs = pixels[a:b, changed] > 128
                intended = corrected_mask if variant == "corrected" else original_mask
                match = float((glyphs == intended[changed]).mean(axis=1).min())
                assert match >= 0.90, match
                evidence_log["cases"][key][profile] = {
                    "observedFrames": observed,
                    "minIoU": score,
                    "changedPixelsMatch": match,
                    "pcmSHA256": pcm,
                }
                print(
                    key,
                    profile,
                    size,
                    round(score, 4),
                    round(match, 4),
                    pcm[:12],
                    flush=True,
                )
        assert digest(base) == before
    (out / "report.json").write_text(
        json.dumps(evidence_log, ensure_ascii=False, indent=2), encoding="utf8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("evidence", type=Path)
    work = Path(tempfile.mkdtemp(prefix="fp-captions-"))
    print(work, flush=True)
    run(parser.parse_args().evidence.resolve(), work)
