"""Create ten immutable local E01 fixtures. No AI checkout needed."""

import argparse
import json
from pathlib import Path

from render import digest, e01, generate_source, readback


def generate(dest):
    if not __debug__:
        raise ValueError("Assertions required")
    row, sha = e01(Path(__file__).resolve().parents[3] / "eval/inputs.jsonl")
    assert sorted(key for key, _ in row["segments"]) == list("abcdefghij")
    dest.mkdir(parents=True, exist_ok=False)
    sources = {}
    for key, text in row["segments"]:
        path = dest / (key + ".mov")
        generate_source(path, key, text)
        assert readback(path) == [(key, n) for n in range(50)]
        sources[key] = {
            "assetId": key,
            "ref": path.name,
            "digestRef": digest(path),
            "durationUs": 2000000,
            "inUs": 0,
            "outUs": 2000000,
            "toneHz": 330 + 30 * (ord(key) - 97),
            "text": text,
        }
    manifest = {"id": "E01", "fps": 25, "inputDigest": sha, "sources": sources}
    output = dest / "manifest.json"
    output.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf8"
    )
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("dest", type=Path)
    print(generate(parser.parse_args().dest.resolve()))
