"""Bounded local A1 experiment. Only reads fixtures generated in its own directory."""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from fractions import Fraction
from math import ceil
from pathlib import Path

import psutil
from run import ENC, FF, encode, probe
from timeline import US, tick


def digest(file):
    h = hashlib.sha256()
    with Path(file).open("rb") as src:
        for chunk in iter(lambda: src.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def measure(stop, peaks):
    parent = psutil.Process()
    while not stop.is_set():
        rss = parent.memory_info().rss
        for child in parent.children():
            try:
                rss += child.memory_info().rss
            except psutil.NoSuchProcess:
                continue
        peaks["rss"] = max(peaks["rss"], rss)
        disk = 0
        for f in Path.cwd().iterdir():
            try:
                disk += f.stat().st_size
            except FileNotFoundError:
                # Atomic publication can rename retry.mp4 between listing and stat.
                if f.name != "retry.mp4":
                    raise
        peaks["disk"] = max(peaks["disk"], disk)
        stop.wait(0.02)


def metadata(file, *, timeout=None):
    v, a = probe(file, timeout=timeout)
    assert v["codec_name"] == "h264" and (v["width"], v["height"]) == (320, 180)
    assert a["channels"] == 1 and a["sample_rate"] == "48000"
    assert v["start_pts"] == a["start_pts"] == 0
    assert not any(s.get("rotation", 0) for s in v.get("side_data_list", []))
    streams = []
    for s in (v, a):
        tb = Fraction(s["time_base"])
        streams.append(
            {
                "streamId": s["index"],
                "type": s["codec_type"],
                "codec": s["codec_name"],
                "firstPts": s["start_pts"],
                "timeBase": {"num": tb.numerator, "den": tb.denominator},
                "durationTicks": s["duration_ts"],
            }
        )
    streams[0].update(
        width=v["width"],
        height=v["height"],
        sar=v["sample_aspect_ratio"],
        fps=v["avg_frame_rate"],
        rotation=0,
        color=v.get("color_space", "unknown"),
    )
    streams[1].update(sampleRate=int(a["sample_rate"]), channels=a["channels"])
    return {
        "assetId": Path(file).stem,
        "digest": digest(file),
        "origin": {"num": 0, "den": 1},
        "probeVersion": "synthetic-1",
        "durationUs": ceil(v["duration_ts"] * US * Fraction(v["time_base"])),
        "streams": streams,
    }


@contextmanager
def decoder(cmd, timeout):
    with subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
    ) as p:
        if timeout is None:
            yield p
            return
        timer = threading.Timer(timeout, p.kill)
        timer.start()
        try:
            yield p
        finally:
            timer.cancel()
            timer.join()


def validate(file, us, index_file=None, *, timeout=None):
    """Stream decoded SHA-256 records. Keep no frame or packet list in memory."""
    cmd = FF + [
        *(["-protocol_whitelist", "file", "-f", "mov"] if timeout is not None else []),
        "-i",
        file,
        "-map",
        "0:v:0",
        "-map",
        "0:a:0",
        "-fps_mode",
        "passthrough",
        "-enc_time_base:v",
        "demux",
        "-c:v",
        "rawvideo",
        "-c:a",
        "pcm_s16le",
        "-f",
        "framehash",
        "-",
    ]
    counts = [0, 0]
    bases = {}
    mismatch = False
    with decoder(cmd, timeout) as p:
        for line in p.stdout:
            if line.startswith("#tb "):
                key, value = line[4:].split(":")
                bases[int(key)] = Fraction(value.strip())
            if line.startswith("#"):
                continue
            stream, _, pts, duration, size, sha = line.strip().split(",")[:6]
            i = int(stream)
            rate = (25, 48000)[i]
            mismatch |= int(pts) * bases[i] != Fraction(counts[i], rate)
            if i == 0:
                mismatch |= int(size) != 320 * 180 * 3 // 2 or int(duration) * bases[
                    i
                ] != Fraction(1, 25)
                if index_file:
                    index_file.write(f"{pts.strip()} {sha.strip()}\n")
                counts[i] += 1
            else:
                mismatch |= int(size) != 2 * int(duration) or bases[i] != Fraction(
                    1, 48000
                )
                counts[i] += int(size) // 2
        if p.wait():
            return {
                "stage": "verify",
                "type": "failed",
                "code": "DECODE_FAILED",
                "retryable": False,
                "decodedFrames": counts[0],
            }
    if mismatch or counts != [tick(us, "1/25"), tick(us, "1/48000")]:
        return {
            "stage": "verify",
            "type": "failed",
            "code": "TIMELINE_MISMATCH",
            "retryable": False,
            "decoded": counts,
        }
    return {
        "stage": "verify",
        "type": "result",
        "durationUs": us,
        "frames": counts[0],
        "samples": counts[1],
        "digest": digest(file),
        "warnings": [],
    }


def exact(asset, receipt, n):
    proxy = asset + ".mp4"
    encode(
        proxy,
        [
            "-i",
            asset + ".mov",
            "-an",
            "-vf",
            "select='not(mod(n,3))',scale=160:90",
            "-fps_mode",
            "passthrough",
            *ENC,
        ],
    )
    # Fixture-only index: proxy samples every third input PTS, without retiming.
    pv = probe(proxy)[0]
    base = Fraction(pv["time_base"])
    rows = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v",
            "-show_entries",
            "frame=pts",
            "-of",
            "csv=p=0",
            proxy,
        ],
        text=True,
    ).splitlines()
    times = [int(row.split(",")[0]) * base for row in rows if row and row[0].isdigit()]
    assert times == [Fraction(k, 25) for k in range(0, n, 3)]
    target = n - 5
    if target % 3 == 0:
        target -= 1
    request = target * 40000 - 17000
    tb = receipt["streams"][0]["timeBase"]
    source_base = Fraction(tb["num"], tb["den"])
    with Path(receipt["indexRef"]).open() as idx:
        for row in idx:
            pts, expected = row.split()
            if int(pts) >= tick(request, source_base):
                break
    assert (
        int(pts) * source_base == Fraction(target, 25)
        and Fraction(target, 25) not in times
    )
    start = time.perf_counter()
    # Input seeking decodes from a preceding keyframe. Preserve timestamps for selection.
    frame = subprocess.check_output(
        FF
        + [
            "-copyts",
            "-ss",
            str(request / US),
            "-i",
            asset + ".mov",
            "-vf",
            f"select='gte(pts,{pts})'",
            "-frames:v",
            "1",
            "-an",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    assert hashlib.sha256(frame).hexdigest() == expected
    return {
        "sourcePts": int(pts),
        "requestUs": request,
        "proxyDigest": digest(proxy),
        "previousProxyUs": int(max(t for t in times if t < Fraction(target, 25)) * US),
        "seekMs": round((time.perf_counter() - start) * 1000, 1),
    }


def verify_and_publish(candidate, us):
    info = metadata(candidate)
    assert info["streams"][1]["codec"] == "aac"
    receipt = validate(candidate, us)
    if receipt["type"] == "result":
        assert info["durationUs"] == us and receipt["digest"] == info["digest"]
        os.replace(candidate, "published.mp4")
    return receipt


def batch(seconds, result):
    elapsed = 0
    for i in range(10):
        asset = f"clip{i}"
        name = asset + ".mov"
        frames = seconds * 25 + (1 if i % 2 else -1)
        us = frames * 40000
        encode(
            name,
            [
                "-f",
                "lavfi",
                "-i",
                f"testsrc2=s=320x180:r=25:d={us / US},hue=h={i * 30}",
                "-f",
                "lavfi",
                "-i",
                f"sine=f={330 + i * 30}:r=48000:d={us / US}",
                *ENC,
                "-g",
                "25",
                "-sc_threshold",
                "0",
                "-c:a",
                "pcm_s16le",
            ],
        )
        rec = metadata(name)
        assert rec["durationUs"] == us
        rec["indexRef"] = asset + ".idx"
        with Path(rec["indexRef"]).open("w") as idx:
            check = validate(name, us, idx)
        assert check["type"] == "result", check
        rec["exact"] = exact(asset, rec, frames)
        result["probe"].append(rec)
        elapsed += us
    result.update(exactMatches=len(result["probe"]), proxyMisses=len(result["probe"]))
    Path("inputs.txt").write_text(
        "".join(f"file clip{i}.mov\n" for i in range(10)), encoding="ascii"
    )
    args = [
        "-f",
        "concat",
        "-safe",
        "1",
        "-i",
        "inputs.txt",
        *ENC,
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
    ]
    # Existing, verified artifact from an earlier revision.
    encode("published.mp4", ["-i", "clip0.mov", "-c:v", "copy", "-c:a", "alac"])
    previous = validate("published.mp4", result["probe"][0]["durationUs"])
    assert previous["type"] == "result", previous
    with subprocess.Popen(
        FF
        + [
            "-stats_period",
            "0.05",
            "-progress",
            "pipe:1",
            "-readrate",
            "2",
            *args,
            "-flush_packets",
            "1",
            "cancel.mp4",
        ],
        stdout=subprocess.PIPE,
        text=True,
    ) as p:
        for line in p.stdout:
            if line.startswith("frame=") and int(line.split("=")[1]) >= 5:
                assert p.poll() is None and Path("cancel.mp4").stat().st_size > 1024
                p.terminate()
                break
        else:
            raise AssertionError("encoder ended before cancellation")
        assert p.wait(timeout=5) != 0
    assert digest("published.mp4") == previous["digest"]
    Path("cancel.mp4").rename("discarded.partial")
    result["cancel"] = {
        "state": "cancelled",
        "partialBytes": Path("discarded.partial").stat().st_size,
        "previousDigest": previous["digest"],
    }
    # Retry from the immutable originals, with a new output name.
    assert all(digest(r["assetId"] + ".mov") == r["digest"] for r in result["probe"])
    start = time.perf_counter()
    encode("retry.mp4", args)
    result["renderSec"] = round(time.perf_counter() - start, 3)
    shutil.copyfile("retry.mp4", "broken.mp4")
    with Path("broken.mp4").open("r+b") as f:
        f.truncate(Path("retry.mp4").stat().st_size // 2)
    assert len(probe("broken.mp4")) == 2
    result["failure"] = verify_and_publish("broken.mp4", elapsed)
    assert result["failure"].get("code") == "DECODE_FAILED", result
    assert digest("published.mp4") == previous["digest"]
    result["wrongPlan"] = verify_and_publish("retry.mp4", elapsed + 40000)
    assert result["wrongPlan"].get("code") == "TIMELINE_MISMATCH"
    assert digest("published.mp4") == previous["digest"]
    start = time.perf_counter()
    result["verify"] = verify_and_publish("retry.mp4", elapsed)
    assert result["verify"]["type"] == "result", result["verify"]
    result["verifySec"] = round(time.perf_counter() - start, 3)
    assert digest("published.mp4") == result["verify"]["digest"] != previous["digest"]
    result.update(status="published", bytes=Path("published.mp4").stat().st_size)


def experiment(seconds):
    if not __debug__ or seconds not in (2, 12):
        raise ValueError("Only the two bounded test scales are supported without -O")
    original = Path.cwd()
    work = Path(tempfile.mkdtemp(prefix="fp-ten-"))
    print(work, flush=True)
    os.chdir(work)
    result = {"probe": [], "peaks": {"rss": 0, "disk": 0}}
    stop = threading.Event()
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            monitor = pool.submit(measure, stop, result["peaks"])
            try:
                batch(seconds, result)
            finally:
                stop.set()
                monitor.result()
        print({k: v for k, v in result.items() if k != "probe"}, flush=True)
        return result
    finally:
        os.chdir(original)
        (work / "receipts.json").write_text(
            json.dumps(result, indent=2), encoding="utf8"
        )


if __name__ == "__main__":
    experiment(2)
