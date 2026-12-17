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


def glyph_coverage(media, gray, lines, frames):
    # Each non-space glyph must retain its own strokes in every expected frame.
    # A whole-caption IoU alone misses a missing full stop.
    face = media.font(15)
    minimum, count, weakest = 1.0, 0, None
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
                if weakest is None or score < minimum:
                    minimum = score
                    weakest = dict(id=key, line=line_no, offset=i, glyph=char, frame=start+index,
                                   matched=int(hits[index]), expected=int(target.sum()))
    return dict(glyphCount=count, minGlyphCoverage=minimum, weakest=weakest)


def run(media_dir, evidence, out):
    require(__debug__, "37eabea uses assertions; do not run with -O")
    sys.path.insert(0, str(media_dir.resolve()))
    import captions as media
    from streaming import digest
    from test_captions import check_pixels

    e01, captions, history, trial = [read(ROOT / name) for name in
        ("e01.json", "captions.json", "caption-history.json", "caption-trial.json")]
    check_e01(e01)
    check_captions(captions, e01)
    check_caption_history(history, e01, captions)
    check_caption_trial(trial, e01, captions, history)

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
    old = next(c for c in captions["references"] if c["id"] == "pdf")
    masks = [media.draw(media.layout(c["displayText"]))[1] for c in (old, history["r3"]["caption"])]
    changed = masks[0] ^ masks[1]
    require(changed.any(), "no distinguishable correction")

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
        gray, pcm = media.media_check(file, base["frames"])
        require(pcm == audio, rev + " PCM")
        observed, score = check_pixels(gray, expected, cues)
        same(observed, row["observedFrames"], "observed frames")
        start, stop = expected["pdf"]
        target = masks[1 if rev == "r3" else 0]
        match = float(((gray[start:stop, changed] > 128) == target[changed]).mean(axis=1).min())
        glyphs = glyph_coverage(media, gray, row["lines"], observed)
        coverage = glyphs["minGlyphCoverage"]
        require(match >= 0.90 and coverage >= 0.90, rev + " glyph mismatch")
        actual = digest(file)
        require(actual == row["download"]["sha256"], rev + " reference encoding differs")
        report["runs"].append(dict(revision=rev, jobId=row["jobId"], planId=row["planId"],
            sha256=actual, pcmSHA256=pcm, observedFrames=observed, minIoU=score,
            changedPixelsMatch=match, **glyphs))
        print(rev, actual, f"IoU={score:.4f} changed={match:.4f} coverage={coverage:.4f}")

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
