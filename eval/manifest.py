"""Offline W02 preflight. Never emit source data or partial acceptance lists."""
import argparse
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from score import invalid, unique


class Rejected(ValueError):
    pass


def require(condition, code, index=0):
    if not condition:
        raise Rejected(f"{code} row={index}")


def shape(obj, fields):
    return isinstance(obj, dict) and obj.keys() == set(fields.split())


def token(value, size=8):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{%d}" % size, value)


def authorized(row, grant, today):
    if not shape(grant, "sourceId sha256 generation localEvaluation status expiresOn"):
        return False
    try:
        expiry = date.fromisoformat(grant["expiresOn"])
    except (TypeError, ValueError):
        return False
    return (grant["localEvaluation"] is True and grant["status"] == "active"
            and expiry.isoformat() == grant["expiresOn"] and today < expiry
            and type(grant["generation"]) is int and type(row["generation"]) is int
            and grant["generation"] == row["generation"] > 0
            and grant["sha256"] == row["sha256"])


def validate(data, today):
    require(shape(data, "version sources grants") and type(data["version"]) is int
            and data["version"] == 1 and isinstance(data["sources"], list)
            and data["sources"] and isinstance(data["grants"], list), "manifest")
    grants = {}
    for i, grant in enumerate(data["grants"], 1):
        require(isinstance(grant, dict) and token(grant.get("sourceId")), "unauthorized", i)
        key = grant["sourceId"]
        require(key not in grants, "duplicate_grant", i)
        grants[key] = grant

    sources, groups, families, hashes = {}, {}, {}, {}
    annotations = set()
    for i, row in enumerate(data["sources"], 1):
        require(shape(row, "sourceId episodeGroup familyId parentId split sha256 "
                           "generation durationUs intervals"), "source", i)
        key, group, family = row["sourceId"], row["episodeGroup"], row["familyId"]
        parent, digest = row["parentId"], row["sha256"]
        require(all(token(x) for x in (key, group, family)) and token(digest, 64)
                and (parent is None or token(parent)), "identifier", i)
        require(key not in sources, "duplicate_source", i)
        require(authorized(row, grants.get(key), today), "unauthorized", i)
        split = row["split"]
        require(split in ("dev", "regression", "holdout"), "split", i)
        require(groups.setdefault(group, split) == split, "split_conflict", i)
        require(families.setdefault(family, group) == group, "family_conflict", i)
        require(hashes.setdefault(digest, group) == group, "digest_conflict", i)
        sources[key] = (group, parent, i)
        duration = row["durationUs"]
        require(type(duration) is int and duration > 0 and isinstance(row["intervals"], list)
                and row["intervals"], "interval", i)
        for span in row["intervals"]:
            require(shape(span, "inUs outUs decision role annotationId"), "interval", i)
            start, end = span["inUs"], span["outUs"]
            require(type(start) is int and type(end) is int and 0 <= start < end <= duration,
                    "interval", i)
            require(span["decision"] in ("keep", "optional", "drop", "review")
                    and span["role"] in ("opening", "body", "supplement", "retake", "correction",
                                         "conflict", "pause", "closing", "other"), "annotation", i)
            ref = span["annotationId"]
            require(token(ref) and ref not in annotations, "annotation_id", i)
            annotations.add(ref)
    require(grants.keys() == sources.keys(), "unused_grant")

    # Parents may occur later. Check every edge before accepting any source.
    checked = set()
    for key in sources:
        path = set()
        while key is not None and key not in checked:
            group, parent, i = sources[key]
            require(key not in path, "cycle", i)
            path.add(key)
            if parent is not None:
                require(parent in sources, "unknown_parent", i)
                require(sources[parent][0] == group, "parent_group", i)
            key = parent
        checked.update(path)
    return dict(sources=len(sources), groups=len(groups), intervals=len(annotations))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    try:
        data = json.loads(args.manifest.read_text(encoding="utf-8-sig"),
                          object_pairs_hook=unique, parse_constant=invalid)
        result = validate(data, datetime.now(timezone.utc).date())
    except Rejected as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (OSError, ValueError, RecursionError):
        print("unreadable_manifest", file=sys.stderr)
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
