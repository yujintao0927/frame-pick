"""One synthetic media request per process. No publication or lease management."""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path

from run import ENC, FF
from streaming import digest, metadata, validate
from timeline import tick


class Rejected(Exception):
    pass


def require(condition, code="INVALID_REQUEST"):
    if not condition:
        raise Rejected(code)


def identifier(value):
    return isinstance(value, str) and re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", value
    )


def positive(n):
    return type(n) is int and 0 < n <= 2**53 - 1


def emit(context, **data):
    print(json.dumps({**context, **data}, separators=(",", ":")), flush=True)


def process(req, ctx, root, attempt):
    require(__debug__ and type(req["protocol"]) is int and req["protocol"] == 1)
    stage = ctx["stage"]
    require(stage in ("probe", "render", "verify"))
    require(req["profileRef"] == "synthetic-180p25", "UNSUPPORTED_PROFILE")
    require(
        identifier(req["jobId"])
        and identifier(req["planId"])
        and identifier(req["revision"])
    )
    require(positive(req["epoch"]) and positive(req["attempt"]))
    limits = req["limits"]
    cap = limits["outputBytes"]
    require(positive(cap) and positive(limits["timeoutSec"]))
    deadline = time.monotonic() + limits["timeoutSec"]

    def remaining():
        left = deadline - time.monotonic()
        require(left > 0, "TIMEOUT")
        return left

    require(
        root.is_dir()
        and attempt.is_dir()
        and root != attempt
        and not any(attempt.iterdir()),
        "INVALID_ATTEMPT",
    )
    entries = req["inputs"]
    require(1 <= len(entries) <= 10 and (stage == "render" or len(entries) == 1))
    files = []
    for item in entries:
        ref = item["ref"]
        require(identifier(ref) and not ref.endswith("."), "INVALID_REF")
        path = root / ref
        require(
            path.is_file() and not path.is_symlink() and path.resolve().parent == root,
            "INVALID_REF",
        )
        require(digest(path) == item["digestRef"], "DIGEST_MISMATCH")
        files.append(path)
    os.chdir(attempt)
    emit(ctx, type="progress", done=0, total=None, unit="frames")
    infos = []
    for path, item in zip(files, entries):
        try:
            info = metadata(path, timeout=remaining())
        except subprocess.CalledProcessError as exc:
            raise Rejected("DECODE_FAILED") from exc
        except (AssertionError, KeyError, ValueError) as exc:
            raise Rejected("UNSUPPORTED_PROFILE") from exc
        v, a = info["streams"]
        require(
            Fraction(v["fps"]) == 25
            and v["sar"] == "1:1"
            and a["codec"] == ("aac" if stage == "verify" else "pcm_s16le"),
            "UNSUPPORTED_PROFILE",
        )
        info["assetId"] = item["assetId"]
        infos.append(info)
    if stage == "verify":
        require(positive(req["durationUs"]))
        result = validate(files[0], req["durationUs"], timeout=remaining())
        remaining()
        if result["type"] == "failed":
            raise Rejected(result["code"])
        require(infos[0]["durationUs"] == req["durationUs"], "TIMELINE_MISMATCH")
        require(result["digest"] == entries[0]["digestRef"], "DIGEST_MISMATCH")
        return {
            "durationUs": result["durationUs"],
            "frames": result["frames"],
            "samples": result["samples"],
            "digestRef": result["digest"],
        }
    if stage == "probe":
        info = infos[0]
        info["digestRef"] = info.pop("digest")
        return info

    args = []
    for path in files:
        args.extend(["-protocol_whitelist", "file", "-f", "mov", "-i", path])
    filters = []
    duration = 0
    for i, (item, info) in enumerate(zip(entries, infos)):
        require(("inUs" in item) == ("outUs" in item), "INVALID_INTERVAL")
        begin, end = item.get("inUs", 0), item.get("outUs", info["durationUs"])
        require(
            type(begin) is int
            and type(end) is int
            and 0 <= begin < end <= info["durationUs"]
            and begin % 40000 == end % 40000 == 0,
            "INVALID_INTERVAL",
        )
        tb = info["streams"][0]["timeBase"]
        base = Fraction(tb["num"], tb["den"])
        filters.append(
            f"[{i}:v]trim=start_pts={tick(begin, base)}:end_pts={tick(end, base)},setpts=PTS-STARTPTS[v{i}]"
        )
        filters.append(
            f"[{i}:a]atrim=start_sample={tick(begin, '1/48000')}:end_sample={tick(end, '1/48000')},asetpts=PTS-STARTPTS[a{i}]"
        )
        duration += end - begin
    pads = "".join(f"[v{i}][a{i}]" for i in range(len(files)))
    filters.append(pads + f"concat=n={len(files)}:v=1:a=1[v][a]")
    args.extend(["-filter_complex", ";".join(filters), "-map", "[v]", "-map", "[a]"])
    target = Path("video.mp4")
    cmd = [flag for flag in FF if flag != "-y"] + [
        "-n",
        *args,
        *ENC,
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        "-fs",
        str(cap),
        target,
    ]
    result = subprocess.run(
        cmd, timeout=remaining(), stderr=subprocess.DEVNULL, check=False
    )
    if target.exists() and target.stat().st_size > cap:
        target.unlink()
        raise Rejected("OUTPUT_LIMIT")
    require(result.returncode == 0, "RENDER_FAILED")
    require(
        metadata(target, timeout=remaining())["durationUs"] == duration,
        "TIMELINE_MISMATCH",
    )
    return {
        "outputRef": target.name,
        "digestRef": digest(target),
        "durationUs": duration,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--attempt", type=Path, required=True)
    args = parser.parse_args()
    ctx = {"jobId": None, "epoch": None, "stage": None}
    ids = []
    try:
        line = sys.stdin.buffer.readline(65537)
        require(len(line) <= 65536)
        req = json.loads(line)
        require(isinstance(req, dict))
        require(
            identifier(req["jobId"])
            and positive(req["epoch"])
            and identifier(req["stage"])
        )
        ctx = {key: req[key] for key in ctx}
        require(isinstance(req["inputs"], list))
        require(all(identifier(entry["assetId"]) for entry in req["inputs"]))
        ids = [entry["assetId"] for entry in req["inputs"]]
        output = process(req, ctx, args.inputs.resolve(), args.attempt.resolve())
    except Rejected as exc:
        code = str(exc)
    except subprocess.TimeoutExpired:
        code = "TIMEOUT"
    except (TypeError, KeyError, ValueError, RecursionError):
        code = "INVALID_REQUEST"
    except (OSError, subprocess.CalledProcessError, AssertionError):
        code = "MEDIA_ERROR"
    else:
        emit(
            ctx,
            type="result",
            assetIds=ids,
            engineVersion="synthetic-2",
            warnings=[],
            **output,
        )
        return 0
    emit(ctx, type="failed", assetIds=ids, code=code, retryable=False)
    return 1


if __name__ == "__main__":
    sys.exit(main())
