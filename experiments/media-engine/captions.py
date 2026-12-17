"""Local, synthetic E01 display experiment. Word times are authored, not recognized."""

import hashlib
import re
import subprocess
from dataclasses import asdict, dataclass, replace

import numpy as np
from e01.render import readback
from PIL import Image, ImageDraw
from run import ENC, FF, encode, font
from streaming import validate
from timeline import Clip, map_span, tick


@dataclass(frozen=True)
class Word:
    id: str
    transcriptRef: str
    begin: int
    end: int
    text: str


@dataclass(frozen=True)
class Caption:
    id: str
    clipId: str
    transcriptRef: str
    wordIds: tuple[str, ...]
    displayText: str
    styleRef: str = "mock-footer-v1"


def simulate(cross=False):
    """Synthetic phrase/word timings, including an intentional display typo fixture."""
    cut = 1120000 if cross else 1000000
    ref = "mock-a-cross" if cross else "mock-a"
    return (
        Word("why", ref, 80000, 520000, "为什么"),
        Word("sent", ref, 600000, cut, "投了"),
        Word("cv", ref, cut, 1400000, "简历"),
        Word("reply", ref, 1501000, 1998000, "没回音？"),
        Word("job", "mock-j", 0, 1320000, "第一步，先看岗位要求。"),
        Word("work", "mock-g", 120000, 1600000, "第二步，写清自己做了什么。"),
        Word("team", "mock-d", 371000, 1786000, "说清个人贡献。"),
        Word("check", "mock-h", 137000, 700000, "第三步，复查"),
        Word("format", "mock-h", 700000, 930000, " PDF "),
        Word("file", "mock-h", 930000, 1200000, "文牛"),
        Word("open", "mock-h", 1200000, 1917000, "是否能打开。"),
        Word("end", "mock-i", 120000, 2000000, "最后，再过一遍。"),
    )


def cue(key, clip, *ids):
    ref = "mock-" + clip
    words = {w.id: w for w in simulate()}
    return Caption(key, clip, ref, ids, "".join(words[i].text for i in ids))


CUES = (
    cue("why", "a", "why"),
    cue("sent", "a", "sent"),
    cue("cv", "a", "cv"),
    cue("reply", "a", "reply"),
    cue("job", "j", "job"),
    cue("work", "g", "work"),
    cue("team", "d", "team"),
    cue("pdf", "h", "check", "format", "file", "open"),
    cue("end", "i", "end"),
)
CORRECT = "第三步，复查 PDF 文件是否能打开。"
CROSS_CUES = tuple(
    replace(c, transcriptRef="mock-a-cross") if c.clipId == "a" else c for c in CUES
)


def correct(cues, key, text):
    if sum(c.id == key for c in cues) != 1:
        raise ValueError("UNKNOWN_CAPTION")
    return tuple(replace(c, displayText=text) if c.id == key else c for c in cues)


def compile_cues(project, words, cues):
    clips = [
        Clip(c["id"], c["assetId"], c["inUs"], c["outUs"], c["startUs"])
        for c in project["clips"]
    ]
    by_id = {c.id: c for c in clips}
    index = {(w.transcriptRef, w.id): w for w in words}
    visible, orphan, cut, projections = [], [], [], []
    for c in cues:
        clip = by_id[c.clipId]
        ref = "mock-a" if c.transcriptRef == "mock-a-cross" else c.transcriptRef
        if ref != "mock-" + clip.asset or not all(
            (c.transcriptRef, k) in index for k in c.wordIds
        ):
            raise ValueError("TRANSCRIPT_MISMATCH")
        anchors = [index[c.transcriptRef, k] for k in c.wordIds]
        for w in anchors:
            crosses = w.begin < clip.begin < w.end or w.begin < clip.end < w.end
            if crosses:
                cut.append(w.id)
            survives = clip.begin <= w.begin < clip.end
            projections.append(
                {
                    "clipId": c.clipId,
                    "transcriptRef": w.transcriptRef,
                    "wordId": w.id,
                    "projectUs": map_span(clips, c.clipId, w.begin, w.end)
                    if survives
                    else None,
                    "cut": crosses,
                }
            )
        # Intersecting a time span alone would resurrect the tail of a deleted word.
        if not all(clip.begin <= w.begin < clip.end for w in anchors):
            orphan.append(c.id)
            continue
        start, stop = map_span(clips, c.clipId, anchors[0].begin, anchors[-1].end)
        lo, hi = tick(start, "1/25"), tick(stop, "1/25")
        if lo >= hi or (visible and lo < visible[-1]["frames"][1]):
            raise ValueError("INVALID_CUE")
        visible.append(
            {
                **asdict(c),
                "projectUs": [start, stop],
                "frames": [lo, hi],
                "lines": layout(c.displayText),
            }
        )
    return {
        "visible": visible,
        "orphanIds": orphan,
        "cutWords": cut,
        "wordProjections": projections,
        "references": [asdict(c) for c in cues],
        "reviewOnly": True,
    }


def layout(text):
    """Small fixture rule: keep Latin tokens intact and punctuation with its predecessor."""
    face = font(15)
    lines = []
    line = ""
    for token in re.findall(r"(?:[A-Za-z0-9]+|.)[，。？！]*", text):
        if face.getlength(token) > 166:
            raise ValueError("TEXT_OVERFLOW")
        if face.getlength(line + token) > 166:
            lines.append(line.rstrip())
            line = token.lstrip()
        else:
            line += token
    lines.append(line.rstrip())
    if len(lines) > 2 or not all(lines):
        raise ValueError("TEXT_OVERFLOW")
    return lines


def draw(lines):
    layer = Image.new("RGBA", (320, 42))
    pen = ImageDraw.Draw(layer)
    for line, y in zip(lines, [2, 21] if len(lines) == 2 else [11], strict=True):
        pen.text((160, y), line, font=font(15), anchor="mt", fill="white")
    x0, y0, x1, y1 = layer.getbbox()
    if x0 < 77 or x1 > 243 or y0 < 2 or y1 > 38:
        raise ValueError("TEXT_OVERFLOW")
    return layer, np.asarray(layer.getchannel("A")) > 128


def render(base, out, key, profile, plan):
    source = base
    if profile == "preview":
        source = out / (key[:2] + "-proxy.mp4")
        if not source.exists():
            encode(
                str(source),
                ["-i", base, "-vf", "scale=160:90", *ENC, "-crf", "24", "-c:a", "copy"],
            )
    label = Image.new("RGBA", (320, 180))
    pen = ImageDraw.Draw(label)
    pen.rectangle((0, 138, 319, 179), fill="#080c15")
    pen.text((300, 43), "模拟词时", anchor="rt", fill="#9cdad8", font=font(14))
    label.save(out / "mock.png")
    args = ["-i", source, "-i", out / "mock.png"]
    filters = ["[0:v]scale=320:180,setsar=1[base]", "[base][1:v]overlay[c1]"]
    for i, c in enumerate(plan["visible"], start=2):
        image = out / f"{key}-{i}.png"
        draw(c["lines"])[0].save(image)
        args.extend(["-i", image])
        a, b = c["frames"]
        filters.append(
            f"[c{i - 1}][{i}:v]overlay=y=138:enable='gte(n,{a})*lt(n,{b})'[c{i}]"
        )
    file = out / f"{key}-{profile}.mp4"
    encode(
        str(file),
        args
        + [
            "-filter_complex",
            ";".join(filters),
            "-map",
            f"[c{len(plan['visible']) + 1}]",
            "-map",
            "0:a:0",
            *ENC,
            "-crf",
            "20" if profile == "preview" else "16",
            "-c:a",
            "copy",
        ],
    )
    return file


def media_check(path, size):
    receipt = validate(path, size * 40000)
    assert receipt["type"] == "result" and receipt["samples"] == size * 1920, receipt
    expected = [(k, n) for k in "ajgdhi" for n in range(50)]
    assert readback(path) == expected[-size:]
    raw = subprocess.check_output(
        FF
        + [
            "-i",
            path,
            "-an",
            "-vf",
            "crop=320:42:0:138",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    pcm = subprocess.check_output(FF + ["-i", path, "-vn", "-f", "f32le", "-"])
    assert len(pcm) == size * 1920 * 4
    return np.frombuffer(raw, np.uint8).reshape(size, 42, 320), hashlib.sha256(
        pcm
    ).hexdigest()
