"""Replay architecture's E01 projects against real generated sources and JSONL processes."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
from render import FF, digest, readback

WORKER = Path(__file__).resolve().parents[1] / "worker.py"


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf8")


def invoke(folder, inputs, req, error=None):
    stage = req["stage"]
    attempt = folder / stage
    attempt.mkdir()
    path = folder / (stage + ".request.jsonl")
    save(path, req)
    proc = subprocess.run(
        [sys.executable, "-B", WORKER, "--inputs", inputs, "--attempt", attempt],
        cwd=attempt,
        input=path.read_bytes(),
        capture_output=True,
        timeout=35,
        check=False,
    )
    (folder / (stage + ".events.jsonl")).write_bytes(proc.stdout)
    events = [json.loads(line) for line in proc.stdout.splitlines()]
    assert events and all(e["type"] == "progress" for e in events[:-1])
    assert all(e[k] == req[k] for e in events for k in ("stage", "jobId", "epoch"))
    result = events[-1]
    assert result["assetIds"] == [s["assetId"] for s in req["inputs"]]
    if error:
        assert (
            proc.returncode and result["type"] == "failed" and result["code"] == error
        ), result
        assert not (attempt / "video.mp4").exists()
    else:
        assert proc.returncode == 0 and result["type"] == "result", result
    return result


def replay(root, contract, project, out):
    if not __debug__:
        raise ValueError("Assertions required")
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf8"))
    sources = manifest["sources"]
    assert manifest["id"] == "E01" and manifest["fps"] == 25
    assert manifest["inputDigest"] == contract["decision"]["metadata"]["inputDigest"]
    assert contract["project"] == project
    assert contract["edit"]["commands"] == [
        {"op": "rippleDelete", "clipId": "a", "fromSourceUs": 0, "toSourceUs": 1000000}
    ]
    bindings = {b["sourceId"]: b["assetId"] for b in contract["bindings"]}
    assert (
        len(contract["bindings"]) == len(set(bindings.values())) == len(bindings) == 10
    )
    assert set(bindings) == set(sources) == set("abcdefghij")
    out.mkdir(parents=True, exist_ok=False)
    save(
        out / "bindings.json",
        [
            {"sourceId": k, "assetId": v, "digestRef": sources[k]["digestRef"]}
            for k, v in bindings.items()
        ],
    )
    for key in sources:
        assert sources[key]["assetId"] == key and sources[key]["ref"] == key + ".mov"
        assert digest(root / sources[key]["ref"]) == sources[key]["digestRef"]
    for revision, plan, seconds in [
        ("r1", project, 12),
        ("r2", contract["editedProject"], 11),
    ]:
        folder = out / revision
        folder.mkdir()
        assert plan["revision"] == revision and plan["overlays"] == []
        save(folder / "project.json", plan)
        items = []
        elapsed = 0
        for clip in plan["clips"]:
            k = clip["assetId"]
            assert clip["startUs"] == elapsed
            elapsed += clip["outUs"] - clip["inUs"]
            items.append(
                {
                    "assetId": bindings[k],
                    "ref": sources[k]["ref"],
                    "digestRef": sources[k]["digestRef"],
                    "inUs": clip["inUs"],
                    "outUs": clip["outUs"],
                }
            )
        assert elapsed == seconds * 1000000
        req = dict(contract["render"], inputs=items)
        if revision == "r1":
            req.update(revision="r1", jobId="job1", planId="plan1")
        else:
            for item, example in zip(items, contract["render"]["inputs"], strict=True):
                assert all(item[k] == example[k] for k in ("assetId", "inUs", "outUs"))
        result = invoke(folder, root, req)
        video = folder / "render" / "video.mp4"
        sha = digest(video)
        assert result["digestRef"] == sha and result["durationUs"] == elapsed
        check = dict(
            req,
            stage="verify",
            inputs=[{"assetId": "rendered", "ref": "video.mp4", "digestRef": sha}],
            durationUs=elapsed,
        )
        verified = invoke(folder, video.parent, check)
        assert verified["digestRef"] == sha and verified["durationUs"] == elapsed
        assert (verified["frames"], verified["samples"]) == (
            seconds * 25,
            seconds * 48000,
        )
        # Oracle independent of worker filters and project conversion.
        expected = [(k, n) for k in "ajgdhi" for n in range(50)]
        if revision == "r2":
            expected = expected[25:]
        frames = readback(video)
        assert frames == expected
        save(folder / "frames.json", frames)
        pcm = subprocess.check_output(FF + ["-i", video, "-vn", "-f", "f32le", "-"])
        windows = np.frombuffer(pcm, "<f4").reshape(-1, 4800)
        tones = np.abs(np.fft.rfft(windows)).argmax(axis=1) * 10
        expected_hz = [sources[k]["toneHz"] for k in "ajgdhi" for _ in range(20)]
        np.testing.assert_array_equal(tones, expected_hz[-seconds * 10 :])
        print(revision, verified, flush=True)
    # Wrong file, retained trusted digest. Then a truncated file with a fresh digest.
    bad = out / "wrong-source"
    bad.mkdir()
    swapped = [dict(s) for s in items]
    swapped[2]["ref"] = sources["e"]["ref"]
    invoke(bad, root, dict(req, inputs=swapped), "DIGEST_MISMATCH")
    broken = out / "truncated"
    broken.mkdir()
    damaged = broken / "video.mp4"
    damaged.write_bytes(video.read_bytes()[: video.stat().st_size // 2])
    check["inputs"][0]["digestRef"] = digest(damaged)
    invoke(broken, broken, check, "DECODE_FAILED")
    assert digest(video) == sha
    print("Rejected swapped source and truncated output", out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("sources", "contract", "project", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    replay(
        args.sources.resolve(),
        json.loads(args.contract.read_text(encoding="utf8")),
        json.loads(args.project.read_text(encoding="utf8")),
        args.output.resolve(),
    )
