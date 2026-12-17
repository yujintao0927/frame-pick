"""Short synthetic MOV experiment only. No changes to the worker or shared schema."""

import json
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from math import ceil

import numpy as np
from e01.render import pictures, readback
from run import ENC, FF, encode, probe
from streaming import validate
from timeline import US, tick

RATE = 48000
FPS = 25


def signal(key):
    """A swept tone with a nonzero attack and an identifiable phase at the cut."""
    t = np.arange(2 * RATE) / RATE
    hz = 440 if key == "a" else 1230
    return np.rint(12000 * np.cos(2 * np.pi * (hz * t + 180 * t * t))).astype("<i2")


@dataclass(frozen=True)
class Clock:
    video_base: Fraction
    pts: tuple[int, ...]
    audio_start: int
    audio_stop: int

    @property
    def first_video(self):
        return self.pts[0] * self.video_base

    @property
    def first_audio(self):
        return Fraction(self.audio_start, RATE)

    @classmethod
    def read(cls, path):
        video, audio = probe(str(path))
        if (
            audio["time_base"] != "1/48000"
            or audio["sample_rate"] != "48000"
            or audio["codec_name"] != "pcm_s16le"
            or audio["channels"] != 1
        ):
            raise ValueError("UNSUPPORTED_AUDIO")
        rows = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_frames",
                    "-show_entries",
                    "frame=media_type,pts,nb_samples",
                    "-of",
                    "json",
                    path,
                ]
            )
        )["frames"]
        frames = tuple(r["pts"] for r in rows if r["media_type"] == "video")
        packets = [r for r in rows if r["media_type"] == "audio"]
        if not frames or not packets or tuple(sorted(set(frames))) != frames:
            raise ValueError("INVALID_PTS")
        start = pos = packets[0]["pts"]
        for r in packets:
            if r["pts"] != pos:
                raise ValueError("DISCONTINUOUS_PCM")
            pos += r["nb_samples"]
        return cls(Fraction(video["time_base"]), frames, start, pos)


def fixtures(work):
    if not __debug__:
        raise ValueError("Run without -O")
    files = {"export": [], "preview": []}
    for key, video_frames, audio_samples in [("a", 50, 102000), ("b", 102, 192000)]:
        raw = work / f"{key}.s16le"
        signal(key).tofile(raw)
        original = work / f"{key}.mov"
        proxy = work / f"{key}-proxy.mov"
        drop = "select='not(eq(mod(n,5),4))'," if key == "a" else ""
        encode(
            str(original),
            [
                "-copyts",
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
                "s16le",
                "-ar",
                "48000",
                "-ac",
                "1",
                "-i",
                raw,
                "-vf",
                f"{drop}setpts=PTS+{video_frames},setsar=1",
                "-af",
                f"asetpts=PTS+{audio_samples}",
                "-fps_mode",
                "passthrough",
                *ENC,
                "-c:a",
                "pcm_s16le",
            ],
            pictures(key, "VFR / 音频晚到" if key == "a" else "CFR / 视频晚到"),
        )
        encode(
            str(proxy),
            [
                "-copyts",
                "-i",
                original,
                "-vf",
                "scale=160:90",
                "-fps_mode",
                "passthrough",
                "-enc_time_base:v",
                "demux",
                *ENC,
                "-c:a",
                "copy",
            ],
        )
        expected = [n for n in range(50) if key == "b" or n % 5 != 4]
        assert readback(original) == [(key, n) for n in expected]
        for profile, path in [("export", original), ("preview", proxy)]:
            clock = Clock.read(path)
            assert [p * clock.video_base for p in clock.pts] == [
                Fraction(video_frames + n, FPS) for n in expected
            ]
            assert (clock.audio_start, clock.audio_stop) == (
                audio_samples,
                audio_samples + 2 * RATE,
            )
            files[profile].append(path)
    return files


def plan(clock, clip, independent=False):
    """Select by frame start. Check representability before generating FFmpeg filters."""
    origin = min(clock.first_audio, clock.first_video)
    vzero = clock.first_video if independent else origin
    azero = clock.first_audio if independent else origin
    begin, end = Fraction(clip.begin, US), Fraction(clip.end, US)
    v_in, v_out = [ceil((vzero + t) / clock.video_base) for t in (begin, end)]
    frames = [p * clock.video_base for p in clock.pts if v_in <= p < v_out]
    if not frames:
        raise ValueError("NO_FRAME")
    shift = Fraction(clip.start, US) - vzero - begin
    # The test uses AVTB for fps conversion. Do not approximate sub-microsecond PTS.
    if (shift * US).denominator != 1 or any((t * US).denominator != 1 for t in frames):
        raise ValueError("UNREPRESENTABLE_PTS")
    slots = [ceil((t + shift) * FPS) for t in frames]
    f0, f1 = [tick(t, "1/25") for t in (clip.start, clip.stop)]
    if len(set(slots)) != len(slots) or slots[-1] >= f1:
        raise ValueError("FRAME_BUDGET")
    a_in, a_out = [ceil((azero + t) * RATE) for t in (begin, end)]
    s0, s1 = [tick(t, "1/48000") for t in (clip.start, clip.stop)]
    if a_out - a_in != s1 - s0:
        raise ValueError("SAMPLE_BUDGET")
    # Equal counts do not guarantee that sample instants coincide on both clocks.
    if ((Fraction(clip.start, US) - azero - begin) * RATE).denominator != 1:
        raise ValueError("SAMPLE_PHASE")
    if a_out > clock.audio_stop or a_out <= clock.audio_start:
        raise ValueError("UNSUPPORTED_AUDIO_GAP")
    return {
        "clip": clip.id,
        "origin": str(origin),
        "videoBase": str(clock.video_base),
        "videoFirstPts": clock.pts[0],
        "audioFirstPts": clock.audio_start,
        "vIn": v_in,
        "vOut": v_out,
        "aIn": a_in,
        "aOut": a_out,
        "shiftUs": int(shift * US),
        "firstSlot": f0,
        "stopSlot": f1,
        "wait": slots[0] - f0,
        "firstSample": s0,
        "stopSample": s1,
        "silence": max(0, clock.audio_start - a_in),
    }


def filters(plans, joint):
    chains = []
    for i, p in enumerate(plans):
        count = p["stopSlot"] - p["firstSlot"]
        # Keep the common phase through fps, then localize and insert the explicit wait.
        chains.append(
            f"[{i}:v]trim=start_pts={p['vIn']}:end_pts={p['vOut']},"
            f"settb=AVTB,setpts=PTS+({p['shiftUs']}),fps=25:round=up,setpts=PTS-STARTPTS,"
            f"tpad=start={p['wait']}:color=black:stop_mode=clone:stop={count},"
            f"trim=end_frame={count},scale=320:180,setsar=1[v{i}]"
        )
        chains.append(
            f"[{i}:a]atrim=start_pts={p['aIn']}:end_pts={p['aOut']},"
            f"asetpts=PTS-STARTPTS,adelay={p['silence']}S:all=1[a{i}]"
        )
    if joint:
        # Negative control: FFmpeg pads the audio to the longer video segment.
        chains.append("[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
        return ";".join(chains)
    for media in ("v", "a"):
        pads = "".join(f"[{media}{i}]" for i in range(len(plans)))
        chains.append(
            f"{pads}concat=n={len(plans)}:v={int(media == 'v')}:a={int(media == 'a')}[{media}]"
        )
    return ";".join(chains)


def audio_samples(path):
    data = subprocess.check_output(FF + ["-i", path, "-vn", "-f", "s16le", "-"])
    return np.frombuffer(data, "<i2")


def decode(path, us):
    receipt = validate(path, us)
    assert receipt["type"] == "result", receipt
    # E01 decodes asset numbers with chr(96 + id). Zero is reserved for a blank.
    frames = [None if frame == (chr(96), 0) else frame for frame in readback(path)]
    waits = [i for i, frame in enumerate(frames) if frame is None]
    if waits:
        select = "+".join(f"eq(n,{i})" for i in waits)
        pixels = subprocess.check_output(
            FF
            + [
                "-i",
                path,
                "-an",
                "-vf",
                f"select='{select}'",
                "-fps_mode",
                "passthrough",
                "-pix_fmt",
                "gray",
                "-f",
                "rawvideo",
                "-",
            ]
        )
        assert len(pixels) == len(waits) * 320 * 180 and max(pixels) <= 8
    return receipt, frames, audio_samples(path)


def render_master(master, files, clips, *, independent=False, joint=False):
    plans = []
    args = ["-copyts"]
    for path, clip in zip(files, clips, strict=True):
        plans.append(plan(Clock.read(path), clip, independent))
        args.extend(["-i", path])
    encode(
        str(master),
        args
        + [
            "-filter_complex",
            filters(plans, joint),
            "-map",
            "[v]",
            "-map",
            "[a]",
            *ENC,
            "-c:a",
            "pcm_s16le",
            "-movie_timescale",
            "48000",
        ],
    )
    return plans


def assemble(work, profile, files, clips, independent=False):
    master = work / f"{profile}.mov"
    movie = work / f"{profile}.mp4"
    plans = render_master(master, files, clips, independent=independent)
    encode(
        str(movie),
        [
            "-i",
            master,
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
        ],
    )
    pcm_info, frames, samples = decode(master, clips[-1].stop)
    aac_info, decoded, aac = decode(movie, clips[-1].stop)
    assert decoded == frames and len(samples) == len(aac)
    first = int(np.flatnonzero(samples)[0])
    attack = int(np.flatnonzero(np.abs(aac.astype(np.int32)) >= 4096)[0])
    assert abs(attack - first) <= 1, (attack, first)
    # Check alignment on both sides of the join, independently of AAC encoder priming.
    split = plans[1]["firstSample"]
    lags = []
    for start in (first, split - 4096, split):
        left = max(0, start - 64)
        template = samples[start : start + 4096].astype(float)
        region = aac[left : start + 4096 + 64].astype(float)
        lags.append(
            int(np.correlate(region, template, mode="valid").argmax()) + left - start
        )
    assert lags == [0, 0, 0], lags
    receipt = {
        "profile": profile,
        "independent": independent,
        "plans": plans,
        "frameBoundaries": [0] + [p["stopSlot"] for p in plans],
        "sampleBoundaries": [0] + [p["stopSample"] for p in plans],
        "firstSignal": first,
        "aacAttack": attack,
        "aacLagSamples": lags,
        "frames": frames,
        "pcm": pcm_info,
        "aac": aac_info,
    }
    (work / f"{profile}.json").write_text(
        json.dumps(receipt, indent=2), encoding="utf8"
    )
    return frames, samples
