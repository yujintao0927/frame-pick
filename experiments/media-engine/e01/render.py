"""Synthetic E01 only. Render whole clips in the supplied M1 project order."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import ENC, FF, encode, font
from streaming import digest, validate


def e01(path):
    (line,) = [
        row
        for row in path.read_text(encoding="utf8").splitlines()
        if json.loads(row)["id"] == "E01"
    ]
    return json.loads(line), hashlib.sha256(line.encode()).hexdigest()


def pictures(key, text):
    title, body = font(30), font(15)
    for n in range(50):
        im = Image.new("RGB", (320, 180), "#122442")
        d = ImageDraw.Draw(im)
        code = (ord(key) - 96) * 64 + n
        for i in range(10):
            d.rectangle(
                (32 * i, 0, 32 * i + 31, 15), "white" if code >> i & 1 else "black"
            )
        d.text((18, 32), f"{key.upper()}   /   {n:02}", "#ffd16e", title)
        d.multiline_text(
            (18, 92),
            "\n".join(text[j : j + 17] for j in range(0, len(text), 17)),
            "white",
            body,
            spacing=7,
        )
        yield im.tobytes()


def readback():
    frames = []
    with subprocess.Popen(
        FF
        + [
            "-i",
            "e01.mp4",
            "-an",
            "-fps_mode",
            "passthrough",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "-",
        ],
        stdout=subprocess.PIPE,
    ) as p:
        while raw := p.stdout.read(320 * 180):
            pixels = np.frombuffer(raw, np.uint8).reshape(180, 320)
            code = int((pixels[8, 16::32] > 128) @ (1 << np.arange(10)))
            frames.append((chr(96 + code // 64), code % 64))
        assert p.wait() == 0
    return frames


def render(sources, b1, project):
    if not __debug__:
        raise ValueError("Assertions required")
    manifest, plan = [
        json.loads(Path(p).read_text(encoding="utf8")) for p in (sources, project)
    ]
    decision, _ = e01(Path(b1))
    row, sha = e01(Path(__file__).resolve().parents[3] / "eval/inputs.jsonl")
    texts = dict(row["segments"])
    assert manifest["id"] == "E01" and manifest["fps"] == 25
    assert decision["metadata"]["method"] == "B1" and decision["review"] == []
    assert decision["metadata"]["inputDigest"] == manifest["inputDigest"] == sha
    assert (
        sorted(decision["order"] + decision["drop"])
        == sorted(texts)
        == list("abcdefghij")
    )
    assert set(manifest["sources"]) == set(texts)
    assert plan["projectId"] == "synthetic-E01" and plan["schemaVersion"] == 1
    assert plan["timeUnit"] == "us" and plan["overlays"] == []
    clips = plan["clips"]
    assert [c["assetId"] for c in clips] == decision["order"]
    for i, c in enumerate(clips):
        assert c["id"] == c["assetId"] and c["startUs"] == i * 2000000
        assert (c["inUs"], c["outUs"]) == (0, 2000000)
    receipt = {
        "b1Digest": digest(b1),
        "projectDigest": digest(project),
        "inputDigest": sha,
    }
    old = Path.cwd()
    work = Path(tempfile.mkdtemp(prefix="fp-e01-"))
    print(work, flush=True)
    os.chdir(work)
    try:
        for key, text in texts.items():
            assert manifest["sources"][key] == {
                "assetId": key,
                "durationUs": 2000000,
                "inUs": 0,
                "outUs": 2000000,
            }
            encode(
                key + ".mov",
                [
                    "-f",
                    "rawvideo",
                    "-pix_fmt",
                    "rgb24",
                    "-s",
                    "320x180",
                    "-r",
                    "25",
                    "-i",
                    "-",
                    "-f",
                    "lavfi",
                    "-i",
                    f"sine=f={30 * (ord(key) - 96) + 300}:r=48000:d=2",
                    "-vf",
                    "setsar=1",
                    *ENC,
                    "-c:a",
                    "pcm_s16le",
                ],
                pictures(key, text),
            )
        Path("clips.txt").write_text(
            "".join(f"file {c['assetId']}.mov\n" for c in clips), encoding="ascii"
        )
        encode(
            "e01.mp4",
            ["-f", "concat", "-safe", "1", "-i", "clips.txt", *ENC, "-c:a", "aac"],
        )
        receipt["verify"] = validate("e01.mp4", len(clips) * 2000000)
        assert receipt["verify"]["type"] == "result", receipt
        frames = readback()
        assert frames == [(key, n) for key in decision["order"] for n in range(50)]
        receipt["frames"] = frames
        Path("receipt.json").write_text(json.dumps(receipt), encoding="utf8")
        print(receipt["verify"])
        return frames
    finally:
        os.chdir(old)
