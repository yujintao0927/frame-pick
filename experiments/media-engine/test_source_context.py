"""Offline E01 source/context checks. PYTHONPATH must point to trusted contracts."""

import json
import subprocess
import sys
import tempfile
import wave
from copy import deepcopy
from pathlib import Path
from unittest import TestCase

import numpy as np
import e01_checks
from captions import simulate
from e01.render import readback
from run import FF
from streaming import digest
from timeline import Clip, US, map_span, sequence

check = TestCase()


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def locate(clips, allowed, source, asset, instance, span=None):
    if asset not in allowed:
        raise ValueError("ACCESS")
    matches = [c for c in clips if c.id == instance]
    if len(matches) != 1 or matches[0].asset != source or allowed[asset] != source:
        raise ValueError("BINDING")
    clip = matches[0]
    # No trustworthy word times: replay the entire retained instance.
    begin, end = (clip.begin, clip.end) if span is None else span
    if not (type(begin) is type(end) is int and 0 <= begin < end <= 2 * US):
        raise ValueError("RANGE")
    if begin < clip.begin or end > clip.end:
        return "source-only"
    return map_span(clips, instance, begin, end)


def decode(path, expected):
    assert readback(path) == expected
    raw = subprocess.check_output(FF + ["-i", path, "-vn", "-f", "s16le", "-"])
    samples = np.frombuffer(raw, "<i2")
    assert len(samples) == len(expected) * 1920
    windows = samples.reshape(-1, 4800)
    tones = np.abs(np.fft.rfft(windows)).argmax(axis=1) * 10
    frequencies = dict(a=330, j=600, g=510, d=420, h=540, i=570)
    assert list(tones) == [frequencies[expected[n * 4800 // 1920][0]] for n in range(len(windows))]
    return samples


def main(root):
    if not __debug__ or not sys.dont_write_bytecode:
        raise ValueError("Run with -B and assertions enabled")
    contract = load(Path(e01_checks.__file__).with_name("e01.json"))
    e01_checks.check_e01(contract)
    for key in ("canRead", "permissionVersion", "verificationEpoch"):
        bad = deepcopy(contract)
        bad["current"][0][key] = False if key == "canRead" else 99
        with check.assertRaisesRegex(ValueError, "^ACCESS$"):
            e01_checks.check_e01(bad)

    evidence, sources = root / "evidence", root / "sources"
    manifest = load(sources / "manifest.json")
    assert manifest["id"] == "E01" and manifest["fps"] == 25
    assert manifest["inputDigest"] == contract["decision"]["metadata"]["inputDigest"]
    ids = {b["sourceId"]: b["assetId"] for b in contract["bindings"]}
    current = {a["assetId"] for a in contract["current"]}
    allowed = {k: s for s, k in ids.items() if k in current}
    bindings = load(evidence / "bindings.json")
    assert len(bindings) == 10 and {b["sourceId"]: b["assetId"] for b in bindings} == ids
    hashes = {b["sourceId"]: b["digestRef"] for b in bindings}
    for source in allowed.values():
        item = manifest["sources"][source]
        assert item["assetId"] == source and item["ref"] == source + ".mov"
        assert (item["inUs"], item["outUs"], item["durationUs"]) == (0, 2 * US, 2 * US)
        assert digest(sources / item["ref"]) == hashes[source] == item["digestRef"]

    clips, audio = {}, {}
    expected = [(k, n) for k in "ajgdhi" for n in range(50)]
    for rev, field, offset in (("r1", "project", 0), ("r2", "editedProject", 25)):
        folder = evidence / rev
        project = load(folder / "project.json")
        assert project == contract[field]
        request = load(folder / "render.request.jsonl")
        assert request["revision"] == rev
        clips[rev] = []
        for c, item in zip(project["clips"], request["inputs"], strict=True):
            s = c["assetId"]
            assert item == dict(assetId=ids[s], ref=s + ".mov", digestRef=hashes[s],
                                inUs=c["inUs"], outUs=c["outUs"])
            clips[rev].append(Clip(c["id"], s, c["inUs"], c["outUs"], c["startUs"]))
        video = folder / "render/video.mp4"
        event = json.loads((folder / "verify.events.jsonl").read_text(encoding="utf8").splitlines()[-1])
        assert event["type"] == "result" and event["stage"] == "verify"
        assert event["jobId"] == request["jobId"] and event["digestRef"] == digest(video)
        audio[rev] = decode(video, expected[offset:])

    a = decode(sources / "a.mov", expected[:50])
    g = decode(sources / "g.mov", expected[100:150])
    r1, r2 = clips["r1"], clips["r2"]
    anchor = ("a", "db-13", "a")
    assert locate(r1, allowed, *anchor) == (0, 2 * US)
    retained = locate(r2, allowed, *anchor)
    assert retained == (0, US)
    assert locate(r2, allowed, *anchor, (0, US)) == "source-only"
    assert locate(r2, allowed, *anchor, (800000, 1200000)) == "source-only"
    join, stop = locate(r2, allowed, "j", "db-76", "j")
    assert (join, stop) == (US, 3 * US)
    assert locate(r2, allowed, "g", "db-55", "g") == (3 * US, 5 * US)
    cv, = [w for w in simulate() if w.transcriptRef == "mock-a" and w.id == "cv"]
    assert locate(r1, allowed, *anchor, (cv.begin, cv.end)) == (US, 1400000)
    assert locate(r2, allowed, *anchor, (cv.begin, cv.end)) == (0, 400000)
    # Mapping-only control, no additional rendered project or grant.
    repeated = sequence(r2[0], Clip("again", "a", US, 2 * US))
    assert locate(repeated, allowed, *anchor) == (0, US)
    assert locate(repeated, allowed, "a", "db-13", "again") == (US, 2 * US)
    for args, reason in (
        (("f", "db-48", "f"), "ACCESS"),
        (("a", "db-76", "a"), "BINDING"),
        (("j", "db-13", "a"), "BINDING"),
        (("a", "db-13", "j"), "BINDING"),
        ((*anchor, (US, US)), "RANGE"),
        ((*anchor, (US, 2 * US + 1)), "RANGE"),
    ):
        with check.assertRaisesRegex(ValueError, "^" + reason + "$"):
            locate(r2, allowed, *args)

    out = Path(tempfile.mkdtemp(prefix="fp-e01-listen-"))
    print(out)
    cut_sample = r2[0].begin * 48000 // US
    join_sample = join * 48000 // US
    radius = 9600  # 200 ms on either side of the boundary
    seam = audio["r2"][join_sample - radius:join_sample + radius]
    assert len(seam) == 19200
    for name, pcm in (("a-source", a), ("a-cut-context", a[cut_sample - radius:cut_sample + radius]),
                      ("a-retained", a[cut_sample:]), ("r2-a-j", seam),
                      ("g-source", g)):
        path = out / (name + ".wav")
        with wave.open(str(path), "wb") as wav:
            wav.setparams((1, 2, 48000, len(pcm), "NONE", ""))
            wav.writeframes(pcm.tobytes())
        with wave.open(str(path), "rb") as wav:
            assert wav.getnframes() == len(pcm) and wav.readframes(len(pcm)) == pcm.tobytes()
        print(name, len(pcm), digest(path)[:12])
    print("E01 r1/r2 verified, 9 rejections, mock timing only, no speech")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
