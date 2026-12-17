"""Map a frozen B1 whole-segment decision to a synthetic M1 1x project."""
import argparse
import hashlib
import json
from pathlib import Path

import director

B1_SHA256 = "36ced8e9b29bb9cfabd0fc67bf7208f31ca36f2935b91341e83a4c7999bb31e1"
MANIFEST = Path(__file__).with_name("e01-sources.json")


def load_json(text):
    return json.loads(text, object_pairs_hook=director.unique_object)


def build(manifest, candidates):
    if hashlib.sha256(Path(director.__file__).read_bytes()).hexdigest() != B1_SHA256:
        raise ValueError("directorMismatch")
    key = manifest["id"]
    row = director.read_inputs(director.INPUT)[key]
    segments, _, digest = row
    if manifest["inputDigest"] != digest or manifest["fps"] != 25:
        raise ValueError("manifestMismatch")
    matches = [item for item in candidates if item["id"] == key]
    if len(matches) != 1:
        raise ValueError("candidateCount")
    if matches[0]["review"]:
        raise ValueError("needsReview")
    expected, _ = director.project({key: row}, "B1")
    if matches != expected:
        raise ValueError("candidateMismatch")

    sources = manifest["sources"]
    if set(sources) != set(segments):
        raise ValueError("sourceMismatch")
    for segment, source in sources.items():
        if not {"assetId", "inUs", "outUs", "durationUs"} <= source.keys():
            raise ValueError("missingEvidence")
        if source["assetId"] != segment:
            raise ValueError("sourceMismatch")
        begin, end, duration = source["inUs"], source["outUs"], source["durationUs"]
        if (any(type(v) is not int for v in (begin, end, duration))
                or not 0 <= begin < end <= duration):
            raise ValueError("invalidInterval")
        # This experiment only covers full takes of exactly 50 frames.
        if begin != 0 or end != duration or duration * manifest["fps"] != 50 * 1_000_000:
            raise ValueError("fixtureMismatch")

    clips = []
    start = 0
    for segment in matches[0]["order"]:
        source = sources[segment]
        clips.append(dict(id=segment, assetId=source["assetId"], inUs=source["inUs"],
                          outUs=source["outUs"], startUs=start))
        start += source["outUs"] - source["inUs"]
    return dict(schemaVersion=1, projectId="synthetic-" + key, revision="r1",
                timeUnit="us", clips=clips, overlays=[])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("candidates", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    args = parser.parse_args()
    try:
        manifest = load_json(args.manifest.read_text(encoding="utf8"))
        rows = map(load_json, args.candidates.read_text(encoding="utf8").splitlines())
        project = build(manifest, rows)
        with args.output.open("x", encoding="utf8") as out:
            print(json.dumps(project, indent=2), file=out)
    except (KeyError, TypeError, AttributeError, ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
