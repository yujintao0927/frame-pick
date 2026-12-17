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
source, = req["inputs"]
data = (args.inputs / source["ref"]).read_bytes()
assert hashlib.sha256(data).hexdigest() == source["digestRef"]
event = {key: req[key] for key in ("jobId", "epoch", "stage")}
print(json.dumps(dict(event, type="progress", done=0, total=None, unit="frames")))
event.update(assetIds=[source["assetId"]], type="result", durationUs=1000000)
if req["stage"] == "render":
    (args.attempt / "video.mp4").write_bytes(data)
    event.update(outputRef="video.mp4", digestRef=source["digestRef"])
else:
    event.update(frames=25, samples=48000, digestRef=source["digestRef"])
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
