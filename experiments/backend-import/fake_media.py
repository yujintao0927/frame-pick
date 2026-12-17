"""Protocol fault injector, never processes media."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

parser = argparse.ArgumentParser()
parser.add_argument("--inputs", type=Path)
parser.add_argument("--attempt", type=Path)
parser.add_argument("--fault")
args = parser.parse_args()
assert "FP_EXPERIMENT_DB" not in os.environ
req = json.load(sys.stdin)
assert req["protocol"] == 1 and not list(args.attempt.iterdir())
sources = req["inputs"]
chunks = []
for source in sources:
    data = (args.inputs / source["ref"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == source["digestRef"]
    chunks.append(data)
event = {key: req[key] for key in ("jobId", "epoch", "stage")}
print(json.dumps(dict(event, type="progress", done=0, total=None, unit="frames")))
event.update(assetIds=[s["assetId"] for s in sources], type="result")
if req["stage"] == "render":
    data = b"".join(chunks)
    duration = sum(s.get("outUs", 1000000) - s.get("inUs", 0) for s in sources)
    target = args.attempt / "video.mp4"
    target.write_bytes(data[:len(data)//2] if args.fault in ("partial","exit","render_failed") else data)
    if args.fault == "render_failed":
        print(json.dumps(dict(event, type="failed", code="RENDER_FAILED", retryable=False)))
        sys.exit(1)
    if args.fault == "exit":
        sys.exit(1)
    event.update(outputRef=target.name, digestRef=hashlib.sha256(data).hexdigest(), durationUs=duration)
    if args.fault == "exit_after_result":
        print(json.dumps(event))
        sys.exit(1)
else:
    duration = req["durationUs"]
    event.update(frames=duration*25//1000000, samples=duration*48000//1000000,
                 durationUs=duration, digestRef=sources[0]["digestRef"])
    if args.fault == "short":
        event["samples"] -= 1
    if args.fault == "missing":
        sys.exit(0)
    if args.fault in ("failed", "cancelled"):
        print(json.dumps(dict(event, type=args.fault, code="DECODE_FAILED", retryable=False)))
        sys.exit(1)
    if args.fault == "wrong":
        event["assetIds"] = ["other"]
    if args.fault == "epoch":
        event["epoch"] -= 1
    if args.fault == "digest":
        event["digestRef"] = "0"*64
    if args.fault == "double":
        print(json.dumps(event))
print(json.dumps(event))
