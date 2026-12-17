"""Inject bad inputs into local copies. Never mutate a producer's output."""
import argparse
import copy
import json
import subprocess
import tempfile
from pathlib import Path

from e01_check import decode, load, project, registration, require, stage


def reject(label, message, func, *args):
    try:
        func(*args)
    except ValueError as exc:
        require(message in str(exc), f"{label}: unexpected failure: {exc}")
        print(json.dumps(dict(case=label, rejected=str(exc))))
        return
    raise ValueError(f"false acceptance: {label}")


def main():
    parser = argparse.ArgumentParser()
    for arg in ("replay", "sources", "contract"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    r1, r2 = args.replay / "r1", args.replay / "r2"
    reject("old-project", "revision", project, load(r1 / "project.json"), "r2")
    reject("old-video", "duration", decode, r1 / "render/video.mp4", "r2")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for label, order, reason in [("reordered", "ajdghi", "frame 100"),
                                     ("missing-d", "ajghi", "duration")]:
            # Synthetic MOVs have aligned PCM and each starts with a keyframe.
            file = folder / (label + ".mp4")
            args_in = []
            for key in order:
                args_in.extend(["-protocol_whitelist", "file", "-f", "mov", "-i",
                                str(args.sources / (key + ".mov"))])
            pads = "".join(f"[{i}:v][{i}:a]" for i in range(len(order)))
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", *args_in,
                            "-filter_complex", pads + f"concat=n={len(order)}:v=1:a=1[v][a]",
                            "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-c:a", "aac",
                            str(file)], check=True, timeout=45)
            reject(label, reason, decode, file, "r1")

        request = r2 / "verify.request.jsonl"
        (folder / request.name).write_bytes(request.read_bytes())
        events = r1 / "verify.events.jsonl"
        (folder / events.name).write_bytes(events.read_bytes())
        reject("late-r1-event", "stale event", stage, folder, "verify", "r2", ["rendered"], {})

    contract = load(args.contract)
    registration(contract["saved"], contract["current"], 1)
    for row in contract["saved"]:
        current = copy.deepcopy(contract["current"])
        target = next(c for c in current if c["assetId"] == row["assetId"])
        target["canRender"] = False
        registration(contract["saved"], current, 0)
        reject("simulated-revocation-" + row["assetId"], "unsafe_registration",
               registration, contract["saved"], current, 1)


if __name__ == "__main__":
    main()
