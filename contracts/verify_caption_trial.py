"""Re-render only the 37eabea E01 review fixture in a fresh temporary directory."""
import argparse
from copy import deepcopy
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys
import tempfile

from caption_checks import check_captions
from caption_history_checks import check_caption_history
from caption_trial_checks import binding_for, check_caption_trial, plan_id
from e01_checks import check_e01, require, same
from verify_caption_report import ROOT, read


def glyph_coverage(media, gray, lines, frames, detail=False):
    # Each non-space glyph must retain its own strokes in every expected frame.
    # A whole-caption IoU alone misses a missing full stop.
    face = media.font(15)
    minimum, count, weakest, entries = 1.0, 0, None, []
    for key, (start, stop) in frames.items():
        rows = lines[key]
        mask = media.draw(rows)[1]
        for line_no, line in enumerate(rows):
            y = (2, 21)[line_no] if len(rows) == 2 else 11
            left = 160 - face.getlength(line) / 2
            edges = [round(left + face.getlength(line[:i])) for i in range(len(line) + 1)]
            for i, char in enumerate(line):
                if char.isspace():
                    continue
                count += 1
                x0, x1 = edges[i:i+2]
                target = mask[y:y+17, x0:x1]
                require(target.any(), "empty glyph template")
                visible = gray[start:stop, y:y+17, x0:x1][:, target] > 128
                hits = visible.sum(axis=1)
                index = int(hits.argmin())
                score = float(hits[index] / target.sum())
                entry = dict(id=key, line=line_no, offset=i, glyph=char, frame=start+index,
                             matched=int(hits[index]), expected=int(target.sum()))
                if detail:
                    entries.append(dict(entry, minCoverage=score))
                if weakest is None or score < minimum:
                    minimum = score
                    weakest = entry
    result = dict(glyphCount=count, minGlyphCoverage=minimum, weakest=weakest)
    if detail:
        result["glyphs"] = entries
    return result


def load_fixtures():
    e01, captions, history, trial = [read(ROOT / name) for name in
        ("e01.json", "captions.json", "caption-history.json", "caption-trial.json")]
    check_e01(e01)
    check_captions(captions, e01)
    check_caption_history(history, e01, captions)
    check_caption_trial(trial, e01, captions, history)
    return e01, captions, history, trial


def inspect_video(media, file, binding, row, trial, detail=False):
    """Decode a supplied file. Never call render or derive the expected text from its receipt."""
    from test_captions import check_pixels

    rev = row["revision"]
    cues = tuple(media.Caption(**dict(c, wordIds=tuple(c["wordIds"]))) for c in binding["references"])
    expected = {c["id"]: tuple(c["frames"]) for c in binding["visible"]}
    gray, pcm = media.media_check(file, binding["base"]["frames"])
    require(pcm == binding["base"]["pcmSHA256"], rev + " PCM")
    try:
        observed, score = check_pixels(gray, expected, cues)
    except (AssertionError, ValueError) as exc:
        raise ValueError(f"{rev} pixels: {exc}") from exc
    same(observed, row["observedFrames"], "observed frames")
    by_revision = {r["revision"]: r for r in trial["runs"]}
    masks = [media.draw(by_revision[name]["lines"]["pdf"])[1] for name in ("r2", "r3")]
    changed = masks[0] ^ masks[1]
    require(changed.any(), "no distinguishable correction")
    start, stop = expected["pdf"]
    pixels = gray[start:stop, changed] > 128
    old_match = float((pixels == masks[0][changed]).mean(axis=1).min())
    new_match = float((pixels == masks[1][changed]).mean(axis=1).min())
    match = new_match if rev == "r3" else old_match
    other = old_match if rev == "r3" else new_match
    glyphs = glyph_coverage(media, gray, row["lines"], observed, detail)
    require(match >= 0.90, rev + " correction mismatch")
    require(other < 0.90, rev + " wrong correction version")
    require(glyphs["minGlyphCoverage"] >= 0.90, f"{rev} glyph mismatch {glyphs['weakest']}")
    return dict(pcmSHA256=pcm, observedFrames=observed, minIoU=score,
                changedPixels=int(changed.sum()), changedPixelsMatch=match,
                oldChangedPixelsMatch=old_match, newChangedPixelsMatch=new_match, **glyphs)


def run(media_dir, evidence, out):
    require(__debug__, "37eabea uses assertions; do not run with -O")
    sys.path.insert(0, str(media_dir.resolve()))
    import captions as media
    from streaming import digest
    from test_captions import check_pixels

    e01, captions, history, trial = load_fixtures()

    source = evidence / "r2" / "render" / "video.mp4"
    base = trial["base"]
    same(read(evidence / "r2" / "project.json"), e01["editedProject"], "source snapshot")
    require(digest(source) == base["sha256"], "source SHA-256")
    require(digest(os.environ["FP_FONT"]) == trial["profile"]["fontSHA256"], "font SHA-256")
    _, audio = media.media_check(source, base["frames"])
    require(audio == base["pcmSHA256"], "source PCM")
    words = media.simulate()
    same([asdict(w) for w in words], captions["words"], "mock transcript")
    expected = {c["id"]: tuple(c["frames"]) for c in captions["plans"]["r2-regular"]["visible"]}

    report = {"base": base, "profile": trial["profile"], "runs": []}
    # Deliberately read older versions after r4. Each gets a separate encode.
    for row in reversed(trial["runs"]):
        rev = row["revision"]
        project = e01["editedProject"] if rev == "r2" else history[rev]
        binding = binding_for(trial, row, project, captions)
        cues = tuple(media.Caption(**dict(c, wordIds=tuple(c["wordIds"]))) for c in binding["references"])
        plan = media.compile_cues(project, words, cues)
        same(plan["references"], binding["references"], "compiled references")
        visible = [{k: c[k] for k in ("id", "projectUs", "frames", "lines")} for c in plan["visible"]]
        same(visible, binding["visible"], "compiled layout")
        require(plan["reviewOnly"] and plan_id(binding) == row["planId"], "plan")
        file = media.render(source, out, row["jobId"], trial["profile"]["mode"], plan)
        metrics = inspect_video(media, file, binding, row, trial)
        actual = digest(file)
        require(actual == row["download"]["sha256"], rev + " reference encoding differs")
        report["runs"].append(dict(revision=rev, jobId=row["jobId"], planId=row["planId"],
            sha256=actual, **metrics))
        print(rev, actual, "IoU={minIoU:.4f} changed={changedPixelsMatch:.4f} "
              "coverage={minGlyphCoverage:.4f}".format(**metrics))

        if rev == "r3":
            broken = deepcopy(plan)
            lines = next(c["lines"] for c in broken["visible"] if c["id"] == "pdf")
            require(lines[-1].endswith("。"), "missing test punctuation")
            lines[-1] = lines[-1][:-1] + "\u3000"  # Keep the advance width.
            bad = media.render(source, out, "fault-no-stop", "export", broken)
            pixels, bad_audio = media.media_check(bad, base["frames"])
            _, whole = check_pixels(pixels, expected, cues)
            fault = glyph_coverage(media, pixels, row["lines"], expected)
            partial = fault["minGlyphCoverage"]
            require(bad_audio == audio and whole >= 0.90 and partial < 0.90
                    and fault["weakest"]["glyph"] == "。", "missing glyph not detected")
            report["fault"] = dict(minIoU=whole, **fault)
            print(f"rejected missing full stop: IoU={whole:.4f} coverage={partial:.4f}")
    require(digest(source) == base["sha256"], "source changed")
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path, help="trusted 37eabea experiments/media-engine directory")
    parser.add_argument("evidence", type=Path, help="local E01 replay directory containing r2/")
    args = parser.parse_args()
    directory = Path(tempfile.mkdtemp(prefix="fp-caption-trial-"))
    print(directory, flush=True)
    run(args.media, args.evidence, directory)
