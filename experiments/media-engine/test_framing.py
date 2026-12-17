"""FP08. Decode the same corrected, simulated E01 cut in two aspect ratios."""

import argparse
import hashlib
import json
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

import numpy as np
from captions import CORRECT, CUES, compile_cues, correct, layout, media_check, simulate
from framing import card, make_proxy, mark_source, markers, render
from PIL import Image
from run import FF, probe
from run import report as metrics
from streaming import digest
from test_captions import R2

# Independent output geometry: (canvas, source rectangle xywh, caption band top).
LANDSCAPE = ((640, 360), (0, 0, 640, 360), 278)
PORTRAIT = ((360, 640), (20, 168, 320, 180), 378)
FILL = ((360, 640), (-396, -4, 1152, 648), 378)
COLLISION = ((360, 640), (20, 168, 320, 180), 192)
CUTS = (25, 75, 125, 175, 225)
STILLS = {0, 2, 3, 178, 179, 222, 223, 274} | {
    n for cut in CUTS for n in (cut - 1, cut)
}
EXPECTED = [(key, n) for key in "ajgdhi" for n in range(50)][25:]


def streams(path, canvas, pcm):
    video, audio = probe(str(path))
    assert (video["width"], video["height"]) == canvas
    assert video["sample_aspect_ratio"] == "1:1" and video["pix_fmt"] == "yuv420p"
    assert audio["sample_rate"] == "48000" and audio["channels"] == 1
    info = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_frames",
            "-show_entries",
            "frame=stream_index,pts,duration,nb_samples",
            "-of",
            "json",
            path,
        ]
    )
    counts = [0, 0]
    for frame in json.loads(info)["frames"]:
        i = frame["stream_index"]
        tb = Fraction((video, audio)[i]["time_base"])
        rate = (25, 48000)[i]
        assert frame["pts"] * tb * rate == counts[i]
        step = frame["nb_samples"] if i else 1
        assert frame["duration"] * tb * rate == step
        counts[i] += step
    assert counts == [275, 528000]
    raw = subprocess.check_output(FF + ["-i", path, "-vn", "-f", "f32le", "-"])
    assert len(raw) == counts[1] * 4 and hashlib.sha256(raw).hexdigest() == pcm
    return {"frames": counts[0], "samples": counts[1], "pcmSHA256": pcm}


def decode(path, canvas):
    w, h = canvas
    cmd = FF + [
        "-i",
        path,
        "-an",
        "-fps_mode",
        "passthrough",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "-",
    ]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as p:
        for _ in range(275):
            yield np.frombuffer(p.stdout.read(w * h * 3), np.uint8).reshape(h, w, 3)
        assert not p.stdout.read(1) and p.wait() == 0


def source_samples(rect, canvas):
    """Project source pixel centres, counting out-of-canvas targets as missing."""
    x, y, w, h = rect
    u = x + ((np.arange(320) + 0.5) * w / 320).astype(int)
    v = y + ((np.arange(180) + 0.5) * h / 180).astype(int)
    inside = np.outer((v >= 0) & (v < canvas[1]), (u >= 0) & (u < canvas[0]))
    return np.ix_(v.clip(0, canvas[1] - 1), u.clip(0, canvas[0] - 1)), inside


def check_captions(bands, width):
    """Classify all on/off frames without using the cue schedule to find the text."""

    def template(text):
        return np.asarray(card(layout(text), width).convert("L")) > 128

    actual = np.stack(bands)
    assert not actual[:, :, :20].any() and not actual[:, :, -20:].any()
    assert not actual[:, :8].any() and not actual[:, -8:].any()
    observed = {}
    seen = np.zeros(275, dtype=bool)
    minimum = 1.0
    for c in correct(CUES, "pdf", CORRECT):
        mask = template(c.displayText)
        iou = (actual & mask).sum(axis=(1, 2)) / (actual | mask).sum(axis=(1, 2))
        hits = np.flatnonzero(iou >= 0.90)
        if len(hits):
            assert not seen[hits].any() and hits[-1] - hits[0] + 1 == len(hits)
            seen[hits] = True
            observed[c.id] = (int(hits[0]), int(hits[-1]) + 1)
            minimum = min(minimum, float(iou[hits].min()))
    assert observed == R2 and np.array_equal(seen, actual.any(axis=(1, 2))), observed
    fixed = template(CORRECT)
    diff = fixed ^ template(next(c.displayText for c in CUES if c.id == "pdf"))
    lo, hi = observed["pdf"]
    # Independent of card(): the first and second lines must both survive.
    lines = [
        int(actual[lo:hi, a:b].sum(axis=(1, 2)).min()) for a, b in [(8, 40), (42, 74)]
    ]
    assert min(lines) > 250, lines
    assert diff.any()
    match = float((actual[lo:hi, diff] == fixed[diff]).mean(axis=1).min())
    assert match >= 0.90
    y, x = np.nonzero(actual.any(axis=0))
    return {
        "observedFrames": observed,
        "minIoU": minimum,
        "correctedPixelMatch": match,
        "changedPixels": int(diff.sum()),
        "minPixelsPerPDFLine": lines,
        "inkBoxInBand": [
            int(x.min()),
            int(y.min()),
            int(x.max()) + 1,
            int(y.max()) + 1,
        ],
    }


def reject_mutations(bands):
    """Verify that small defects in the decoded portrait export fail inspection."""
    for defect in ("lost_line", "overflow", "early", "late"):
        changed = list(bands)
        if defect == "lost_line":
            changed[179] = bands[179].copy()
            changed[179][42:74] = False
        elif defect == "overflow":
            changed[222] = bands[222].copy()
            changed[222][35, 1] = True
        elif defect == "early":
            changed[178] = bands[179]
        else:
            changed[223] = bands[222]
        try:
            check_captions(changed, 360)
        except AssertionError:
            continue
        raise AssertionError(f"Undetected caption defect: {defect}")


def inspect(path, geometry, pcm):
    canvas, rect, top = geometry
    result = streams(path, canvas, pcm)
    coords, inside = source_samples(rect, canvas)
    masks = markers()[1]
    coverage = {k: [] for k in masks}
    snapshots, bands, missing = {}, [], []
    # Cyan subject and four corner marks, separately protected white key glyphs.
    for n, rgb in enumerate(decode(path, canvas)):
        # Scan the whole image independently of the expected framing transform.
        red, green, blue = rgb.transpose(2, 0, 1)
        if not ((red < 90) & (green > 185) & (blue > 160)).any():
            missing.append(n)
        src = rgb[coords]
        for name, mask in masks.items():
            colors = src[mask]
            lit = (colors[:, 1] > 130) & (colors[:, 2] > 130)
            if name == "key":
                lit &= colors[:, 0] > 130
            else:
                lit &= colors[:, 0] < 120
            coverage[name].append(float((lit & inside[mask]).mean()))
        if n in STILLS:
            Image.fromarray(rgb).save(path.with_name(f"{path.stem}-{n:03}.png"))
        if inside[8, 16::32].all():
            bits = src[8, 16::32, 1] > 128
            code = sum(int(bit) << i for i, bit in enumerate(bits))
            source = (chr(96 + (code >> 6)), code & 63)
            assert source == EXPECTED[n], (path, n, source)
            if n in STILLS:
                snapshots[n] = source
        bands.append(rgb[top : top + 82, :, 1] > 128)

    issues = []
    # A lost object outside the frame and a covered object need different remedies.
    for name, mask in masks.items():
        clipped = not inside[mask].all()
        bad = np.flatnonzero((np.array(coverage[name]) < 0.90) | clipped)
        if not len(bad):
            continue
        rows = coords[0][:, 0][mask.any(axis=1)]
        intersects_band = ((rows >= top) & (rows < top + 82)).any()
        reason = (
            "cropped" if clipped else ("covered" if intersects_band else "lowDetail")
        )
        issues.append(
            {"target": name, "reason": reason, "first": int(bad[0]), "frames": len(bad)}
        )
    result.update(
        status="待调整" if issues else "样例通过",
        issues=issues,
        minCoverage={k: min(v) for k, v in coverage.items()},
        sourceAtFrames=snapshots,
        noCyanFrames=missing,
        bandTop=top,
        sourceRectXYWH=rect,
        canvas=canvas,
        encode=metrics["jobs"][str(path)],
        sha256=digest(path),
    )
    # Only an isolated caption band has a reliably dark background on off frames.
    if not any(issue["reason"] in ("cropped", "covered") for issue in issues):
        assert set(snapshots) == STILLS and not missing
        result.update(check_captions(bands, canvas[0]))
        if path.stem == "portrait-export":
            reject_mutations(bands)
    return result


def run(folder, out):
    if not __debug__:
        raise ValueError("Assertions required")
    base = folder / "render/video.mp4"
    project_path = folder / "project.json"
    project = json.loads(project_path.read_text(encoding="utf8"))
    assert project["projectId"] == "synthetic-E01" and project["revision"] == "r2"
    before = digest(base)
    _, pcm = media_check(base, 275)
    plan = compile_cues(project, simulate(), correct(CUES, "pdf", CORRECT))
    assert {c["id"]: tuple(c["frames"]) for c in plan["visible"]} == R2
    lines = next(c["lines"] for c in plan["visible"] if c["id"] == "pdf")
    assert lines == ["第三步，复查 PDF 文件", "是否能打开。"]
    try:
        card(["PDF " * 12], 360)
    except ValueError as exc:
        assert str(exc) == "TEXT_OVERFLOW"
    else:
        raise AssertionError("Oversized portrait text accepted")
    report = {
        "simulated": True,
        "reviewOnly": True,
        "projectId": project["projectId"],
        "revision": project["revision"],
        "projectSHA256": digest(project_path),
        "sourceSHA256": before,
        "plan": plan,
        "cases": {},
    }
    marked = mark_source(base, out)
    streams(marked, (320, 180), pcm)
    proxy = make_proxy(marked, out, 256, 144)
    low = make_proxy(marked, out, 160, 90)
    for view, geometry, profile, source in [
        ("landscape", LANDSCAPE, "preview", proxy),
        ("landscape", LANDSCAPE, "export", marked),
        ("portrait", PORTRAIT, "preview", proxy),
        ("portrait", PORTRAIT, "export", marked),
        ("portrait", PORTRAIT, "preview-160", low),
        ("fill", FILL, "export", marked),
        ("collision", COLLISION, "export", marked),
    ]:
        path = render(source, out, view, profile, plan)
        result = inspect(path, geometry, pcm)
        result["input"] = source.name
        issues = {i["target"]: i for i in result["issues"]}
        print(
            path.stem,
            sorted({i["reason"] for i in issues.values()}) or "ok",
            "key",
            round(result["minCoverage"]["key"], 4),
            "caption IoU",
            result.get("minIoU"),
            flush=True,
        )
        if profile == "preview-160":
            assert result["status"] == "待调整" and set(issues) == {"key"}
            assert (
                issues["key"]["reason"] == "lowDetail"
                and issues["key"]["frames"] == 275
            )
        elif view in ("landscape", "portrait"):
            assert result["status"] == "样例通过"
        else:
            assert result["status"] == "待调整"
            expected = (
                list(range(275))
                if view == "fill"
                else [n for a, b in R2.values() for n in range(a, b)]
            )
            assert result["noCyanFrames"] == expected
            assert (not result["sourceAtFrames"]) == (view == "fill")
            for target in ("subject", "key"):
                issue = issues[target]
                assert issue["reason"] == ("cropped" if view == "fill" else "covered")
                assert issue["first"] == 0 and issue["frames"] == len(expected)
        report["cases"][path.stem] = result
    assert digest(base) == before
    assert digest(project_path) == report["projectSHA256"]
    (out / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("evidence", type=Path)
    work = Path(tempfile.mkdtemp(prefix="fp-framing-"))
    print(work, flush=True)
    run(parser.parse_args().evidence.resolve() / "r2", work)
