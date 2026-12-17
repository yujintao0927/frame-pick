"""Reproducible synthetic media experiment. No user inputs or remote services."""

import hashlib
import json
import os
import subprocess
import tempfile
import time
from fractions import Fraction
from pathlib import Path

import numpy as np
import psutil
from PIL import Image, ImageDraw, ImageFont
from timeline import US, map_span, revisions, tick

FF = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-y"]
ENC = ["-c:v", "libx264", "-threads", "4", "-preset", "veryfast", "-pix_fmt", "yuv420p"]
report = {"jobs": {}, "streams": {}}


def encode(name, args, frames=None):
    start = time.perf_counter()
    with subprocess.Popen(
        FF + args + [name], stdin=subprocess.PIPE if frames else None
    ) as p:
        proc = psutil.Process(p.pid)
        peak = 0

        def sample():
            nonlocal peak
            try:
                mem = proc.memory_info()
                peak = max(peak, getattr(mem, "peak_wset", mem.rss))
            except psutil.NoSuchProcess:
                pass

        if frames:
            with p.stdin:
                for frame in frames:
                    p.stdin.write(frame)
                    sample()
        while p.poll() is None:
            sample()
            time.sleep(0.005)
        if p.returncode:
            raise RuntimeError(name)
    report["jobs"][name] = {
        "seconds": round(time.perf_counter() - start, 3),
        "MiB": round(peak / 2**20, 2),
        "bytes": Path(name).stat().st_size,
    }


def probe(name, *, timeout=None):
    data = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                *(
                    ["-protocol_whitelist", "file", "-f", "mov"]
                    if timeout is not None
                    else []
                ),
                name,
            ],
            timeout=timeout,
            stderr=subprocess.PIPE,
        )
    )
    report["streams"][name] = data
    return data["streams"]


def index(name):
    return json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_frames",
                "-show_entries",
                "frame=pts,key_frame",
                "-of",
                "json",
                name,
            ]
        )
    )["frames"]


def font(size):
    return ImageFont.truetype(os.environ["FP_FONT"], size)


def pattern(asset, w, h, count):
    bg = Image.new("RGB", (w, h), "#122442" if asset == "A" else "#103638")
    title = font(w // 16)
    small = font(w // 36)
    for n in range(count):
        im = bg.copy()
        draw = ImageDraw.Draw(im)
        # Nine blocks encode the source and its presentation-order frame number.
        value = n + (256 if asset == "B" else 0)
        for i in range(9):
            x = w * i // 16
            draw.rectangle(
                (x, 0, x + w // 16 - 1, h // 10), "white" if value >> i & 1 else "black"
            )
        draw.text((w // 12, h // 3), f"{asset}   /   {n:03}", "#fbf7ee", title)
        draw.text((w // 12, h * 3 // 5), "源帧编号    FRAME PICK", "#9ddada", small)
        draw.rectangle((0, h - 8, w * (n + 1) // count, h), "#ffbc54")
        yield im.tobytes()


def fixtures():
    for asset, w, h, fps, seconds in [("A", 640, 360, 25, 8), ("B", 960, 540, 30, 6)]:
        tone = "440" if asset == "A" else "if(lt(t,2),660,880)"
        encode(
            asset + ".mp4",
            [
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-s",
                f"{w}x{h}",
                "-r",
                str(fps),
                "-i",
                "-",
                "-f",
                "lavfi",
                "-i",
                f"aevalsrc='0.22*sin(2*PI*t*{tone})':s=48000:d={seconds}",
                *ENC,
                "-g",
                "250",
                "-sc_threshold",
                "0",
                "-c:a",
                "aac",
            ],
            pattern(asset, w, h, fps * seconds),
        )
        encode(
            asset + "-proxy.mp4",
            [
                "-i",
                asset + ".mp4",
                "-vf",
                "scale=320:180",
                *ENC,
                "-crf",
                "26",
                "-g",
                str(fps),
                "-c:a",
                "copy",
            ],
        )
    caption = Image.new("RGBA", (960, 540))
    d = ImageDraw.Draw(caption)
    d.rounded_rectangle((290, 418, 670, 492), 18, "#000000c0")
    d.text((480, 451), "提示词 · 第二步", "white", font(38), anchor="mm")
    caption.save("caption.png")
    badge = Image.new("RGBA", (120, 120))
    d = ImageDraw.Draw(badge)
    d.ellipse((2, 2, 117, 117), "#ffbc54")
    d.line([(30, 60), (51, 81), (91, 38)], "#162642", 10)
    badge.save("badge.png")


def render(clips, name, preview=False):
    args, graph = [], []
    for i, c in enumerate(clips):
        file = c.asset + ("-proxy.mp4" if preview else ".mp4")
        args.extend(["-i", file])
        video, audio = probe(file)
        assert (
            audio["sample_rate"] == "48000"
            and video["start_pts"] == audio["start_pts"] == 0
        )
        tb = video["time_base"]
        lo, hi = tick(c.begin, tb), tick(c.end, tb)
        if not preview:
            keys = {f["pts"]: f["key_frame"] for f in index(file)}
            assert keys[lo] == keys[hi] == 0
        graph.extend(
            [
                (
                    f"[{i}:v]trim=start_pts={lo}:end_pts={hi},setpts=PTS-STARTPTS,"
                    f"fps=30:round=up,scale=960:540,setsar=1[v{i}]"
                ),
                (
                    f"[{i}:a]atrim=start_sample={tick(c.begin, '1/48000')}:"
                    f"end_sample={tick(c.end, '1/48000')},asetpts=PTS-STARTPTS[a{i}]"
                ),
            ]
        )
    args.extend(
        [
            "-i",
            "caption.png",
            "-i",
            "badge.png",
            "-f",
            "lavfi",
            "-i",
            f"sine=f=220:r=48000:d={clips[-1].stop / US}",
        ]
    )
    on, off = map_span(clips, "b", 2 * US, 3 * US)
    enable = f"enable='gte(t,{on / US})*lt(t,{off / US})'"
    size = "320:180" if preview else "960:540"
    graph.extend(
        [
            "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]",
            f"[v][2:v]overlay={enable}[text]",
            f"[text][3:v]overlay=x='600+150*(t-{on / US})':y=180:{enable},scale={size}[out]",
            "[4:a]volume=0.2[music]",
            "[a][music]amix=inputs=2:duration=first:normalize=0[mix]",
        ]
    )
    encode(
        name,
        args
        + [
            "-filter_complex",
            ";".join(graph),
            "-map",
            "[out]",
            "-map",
            "[mix]",
            *ENC,
            "-crf",
            "26" if preview else "18",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
        ],
    )


def verify(name, seconds):
    v, a = probe(name)
    assert v["codec_name"] == "h264" and a["codec_name"] == "aac"
    assert (v["width"], v["height"]) == (
        (320, 180) if name == "preview.mp4" else (960, 540)
    )
    assert a["sample_rate"] == "48000" and a["channels"] == 1 and a["start_pts"] == 0
    assert Fraction(v["duration"]) == Fraction(a["duration"]) == seconds
    pts = [f["pts"] * Fraction(v["time_base"]) for f in index(name)]
    assert pts == [Fraction(n, 30) for n in range(30 * seconds)]
    raw = subprocess.check_output(
        FF
        + [
            "-i",
            name,
            "-vf",
            "scale=320:180",
            "-pix_fmt",
            "rgb24",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    rgb = np.frombuffer(raw, np.uint8).reshape(-1, 180, 320, 3)
    ids = (rgb[:, 8, 10:180:20, 0] > 128) @ (1 << np.arange(9))
    cut = seconds - 4
    expected = [(7 - cut) * 25 + n * 25 // 30 for n in range(cut * 30)] + list(
        range(286, 406)
    )
    np.testing.assert_array_equal(ids, expected)
    # White glyphs and moving amber circle occupy separate regions.
    caption = rgb[:, 140:163, 98:222].min(axis=3).max(axis=(1, 2)) > 170
    active = np.arange((cut + 1) * 30, (cut + 2) * 30)
    np.testing.assert_array_equal(np.flatnonzero(caption), active)
    orange = rgb[:, 60:100, 190:, 0] > 175
    np.testing.assert_array_equal(np.flatnonzero(orange.any(axis=(1, 2))), active)
    centers = [np.where(orange[n])[1].mean() + 190 for n in active]
    np.testing.assert_allclose(centers, 220 + np.arange(30) * 50 / 30, atol=2)
    pcm = subprocess.check_output(FF + ["-i", name, "-vn", "-f", "f32le", "-"])
    samples = np.frombuffer(pcm, "<f4")
    assert 0 <= len(samples) - seconds * 48000 < 1024 and np.abs(samples).max() < 1
    blocks = samples[: seconds * 48000].reshape(-1, 2400)
    spectrum = np.abs(np.fft.rfft(blocks))
    np.testing.assert_array_equal(
        spectrum.argmax(axis=1) * 20, [440] * int(cut * 20) + [660] * 20 + [880] * 60
    )
    assert spectrum[:, 11].min() > 5  # 220 Hz backing track
    report["jobs"][name].update(
        frames=len(ids), tailSamples=len(samples) - seconds * 48000
    )
    return rgb


def edge_cases():
    # Reassemble a non-keyframe split and compare decoded pictures byte for byte.
    split = tick(3_017_000, probe("A.mp4")[0]["time_base"])
    hashes = []
    for vf in [
        "null",
        (
            f"split[l][r];[l]trim=end_pts={split},setpts=PTS-STARTPTS[x];"
            f"[r]trim=start_pts={split},setpts=PTS-STARTPTS[y];[x][y]concat=n=2:v=1:a=0"
        ),
    ]:
        raw = subprocess.check_output(
            FF + ["-i", "A.mp4", "-an", "-filter_complex", vf, "-f", "framemd5", "-"]
        )
        hashes.append(
            [
                line.split(b",")[-1]
                for line in raw.splitlines()
                if not line.startswith(b"#")
            ]
        )
    assert len(hashes[0]) == 200 and hashes[0] == hashes[1]
    # Preserve a delayed audio start on the shared clock.
    encode(
        "delay.mov",
        [
            "-i",
            "A.mp4",
            "-itsoffset",
            "0.125",
            "-i",
            "A.mp4",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "copy",
            "-c:a",
            "pcm_s16le",
        ],
    )
    v, a = probe("delay.mov")
    assert v["start_pts"] == 0 and a["start_pts"] * Fraction(
        a["time_base"]
    ) == Fraction(1, 8)
    audio = subprocess.check_output(
        FF
        + [
            "-i",
            "delay.mov",
            "-af",
            "aresample=48000:first_pts=0",
            "-vn",
            "-f",
            "s16le",
            "-",
        ]
    )
    signal = np.frombuffer(audio, "<i2")
    assert not signal[:6000].any() and np.max(signal[6000:6480]) > 5000
    encode(
        "rotated.mp4", ["-display_rotation", "90", "-i", "A.mp4", "-an", "-c", "copy"]
    )
    streams = probe("rotated.mp4")
    assert len(streams) == 1 and streams[0]["side_data_list"][0]["rotation"] == 90
    encode("upright.png", ["-i", "rotated.mp4", "-frames:v", "1"])
    assert Image.open("upright.png").size == (360, 640)
    encode(
        "silent.mp4",
        [
            "-i",
            "rotated.mp4",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=mono:d=8",
            *ENC,
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
        ],
    )
    video, audio_stream = probe("silent.mp4")
    assert (video["width"], video["height"]) == (360, 640)
    assert Fraction(audio_stream["duration"]) == 8
    silence = subprocess.check_output(
        FF + ["-i", "silent.mp4", "-vn", "-f", "s16le", "-"]
    )
    assert silence == bytes(48000 * 8 * 2)
    # A truncated container must fail strict decoding.
    payload = Path("silent.mp4").read_bytes()
    Path("broken.mp4").write_bytes(payload[: len(payload) // 2])
    assert len(probe("broken.mp4")) == 2
    result = subprocess.run(
        FF + ["-i", "broken.mp4", "-f", "null", "-"], check=False, capture_output=True
    )
    assert result.returncode != 0 and result.stderr
    # Keep frame 30 but remove every fifth frame starting at index 4.
    src = ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=30000/1001:d=2"]
    select = "select='not(eq(mod(n,5),4))'"
    encode("vfr.mp4", src + ["-vf", select, "-fps_mode", "passthrough", *ENC])
    tb = Fraction(probe("vfr.mp4")[0]["time_base"])
    times = [f["pts"] * tb for f in index("vfr.mp4")]
    assert len(set(np.diff(times))) == 2
    bound = 1_017_000
    expected = [t for t in times if t < Fraction(bound, US)]
    assert len(expected) == 25
    for label, trim in [
        ("decimal", "end=1.017"),
        ("ticks", f"end_pts={tick(bound, '1001/30000')}"),
    ]:
        out = label + ".mp4"
        encode(
            out,
            src + ["-vf", select + ",trim=" + trim, "-fps_mode", "passthrough", *ENC],
        )
        base = Fraction(probe(out)[0]["time_base"])
        actual = [f["pts"] * base for f in index(out)]
        report[label] = len(actual)
        if label == "ticks":
            assert actual == expected
    encode(
        "file-cut.mp4",
        [
            "-i",
            "vfr.mp4",
            "-vf",
            f"trim=end_pts={tick(bound, tb)}",
            "-fps_mode",
            "passthrough",
            *ENC,
        ],
    )
    out_tb = Fraction(probe("file-cut.mp4")[0]["time_base"])
    assert [f["pts"] * out_tb for f in index("file-cut.mp4")] == expected


def derivatives():
    encode(
        "wave.png",
        [
            "-i",
            "A.mp4",
            "-filter_complex",
            "showwavespic=s=640x100:colors=teal",
            "-frames:v",
            "1",
            "-an",
        ],
    )
    encode("speech.wav", ["-i", "A.mp4", "-vn", "-ar", "16000", "-ac", "1"])
    for file in ("A.mp4", "A-proxy.mp4"):
        elapsed = []
        for pos in (0, 6.4, 1.2, 4.8, 3.6):
            start = time.perf_counter()
            frame = subprocess.check_output(
                FF
                + [
                    "-ss",
                    str(pos),
                    "-i",
                    file,
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=320:180",
                    "-pix_fmt",
                    "gray",
                    "-f",
                    "rawvideo",
                    "-",
                ]
            )
            elapsed.append(round(1000 * (time.perf_counter() - start), 1))
            pixels = np.frombuffer(frame, np.uint8).reshape(180, 320)
            assert (pixels[8, 10:180:20] > 128) @ (1 << np.arange(9)) == round(pos * 25)
        report["jobs"][file]["seekMs"] = elapsed


def main():
    if not __debug__:
        raise RuntimeError("Run without -O to enable assertions")
    before, after = revisions()
    work = Path(tempfile.mkdtemp(prefix="frame-pick-"))
    print(work, flush=True)
    os.chdir(work)
    report["version"] = subprocess.check_output(
        ["ffmpeg", "-version"], text=True
    ).splitlines()[0]
    report["font"] = hashlib.sha256(
        Path(os.environ["FP_FONT"]).read_bytes()
    ).hexdigest()
    try:
        fixtures()
        edge_cases()
        derivatives()
        render(before, "r1.mp4")
        verify("r1.mp4", 9)
        render(after, "preview.mp4", True)
        render(after, "final.mp4")
        preview, final = verify("preview.mp4", 8), verify("final.mp4", 8)
        error = np.abs(preview.astype(np.int16) - final).mean(axis=(1, 2, 3))
        report["maxFrameMAE"] = float(error.max())
        assert error.max() < 8
        Image.fromarray(final[165]).save("check.png")
        print(json.dumps({k: v for k, v in report.items() if k != "streams"}, indent=2))
    finally:
        Path("metrics.json").write_text(json.dumps(report, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
