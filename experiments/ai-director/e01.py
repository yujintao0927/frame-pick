"""One offline E01 request on stdin. No caller-provided paths or decisions."""
import argparse
import hashlib
import json
import re
import sys

import clips
import director


class Refused(ValueError):
    """Fixed diagnostic code safe to return to the caller."""


def index(records, sources, imported):
    if type(records) is not list or len(records) != len(sources):
        raise Refused("sourceMismatch")
    fields = {"sourceId", "assetId", "digestRef"}
    if imported:
        fields.add("durationUs")
    result, assets, digests = {}, set(), set()
    for item in records:
        if not isinstance(item, dict) or item.keys() != fields:
            raise Refused("invalidImport")
        key, asset, digest = item["sourceId"], item["assetId"], item["digestRef"]
        if not isinstance(key, str) or key not in sources:
            raise Refused("sourceMismatch")
        if (not isinstance(asset, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", asset)
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise Refused("invalidImport")
        if imported and (type(item["durationUs"]) is not int
                         or item["durationUs"] != sources[key]["durationUs"]):
            raise Refused("invalidImport")
        if key in result or asset in assets or digest in digests:
            raise Refused("duplicateBinding")
        result[key] = (asset, digest)
        assets.add(asset)
        digests.add(digest)
    return result


def resolve(request):
    if not isinstance(request, dict) or request.keys() != {"bindings", "imports"}:
        raise Refused("invalidRequest")
    manifest = clips.load_json(clips.MANIFEST.read_text(encoding="utf8"))
    sources = manifest["sources"]
    bindings = index(request["bindings"], sources, False)
    if bindings != index(request["imports"], sources, True):
        raise Refused("bindingMismatch")

    key = manifest["id"]
    rows = director.read_inputs(director.INPUT)
    candidates, errors = director.project({key: rows[key]}, "B1")
    if errors or len(candidates) != 1:
        raise Refused("invalidDecision")
    if candidates[0]["review"]:
        raise Refused("needsReview")
    project = clips.build(manifest, candidates)
    resolved = [dict(c, assetId=bindings[c["assetId"]][0]) for c in project["clips"]]
    return dict(decision=candidates[0], project=project, resolvedClips=resolved)


def example():
    sources = clips.load_json(clips.MANIFEST.read_text(encoding="utf8"))["sources"]
    # Stand-in hashes only. Real runs bind independently generated media bytes.
    bindings = [dict(sourceId=k, assetId=f"db-{i:02d}",
                     digestRef=hashlib.sha256(f"example-{k}".encode()).hexdigest())
                for i, k in enumerate(sources)]
    imports = [dict(b, durationUs=sources[b["sourceId"]]["durationUs"])
               for b in reversed(bindings)]
    return dict(bindings=bindings, imports=imports)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--example", action="store_true")
    args = parser.parse_args()
    try:
        if args.example:
            result = example()
        else:
            try:
                request = clips.load_json(sys.stdin.buffer.read().decode("utf8"))
            except (ValueError, RecursionError):
                raise Refused("invalidRequest") from None
            result = resolve(request)
    except Refused as exc:
        result = {"error": str(exc)}
    except (KeyError, OSError, ValueError, TypeError, AttributeError):
        result = {"error": "invalidFixture"}
    print(json.dumps(result, separators=(",", ":")))
    return 2 if "error" in result else 0


if __name__ == "__main__":
    sys.exit(main())
