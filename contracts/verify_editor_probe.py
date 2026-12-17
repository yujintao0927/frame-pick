"""Compare the frozen editor probe with local whole utterances. No media lookup."""
import json
from pathlib import Path
import subprocess
import sys
from copy import deepcopy

from e01_checks import digest, require, same

ROOT = Path(__file__).resolve().parents[1]


def check_source(source, key, segment, lines, binding):
    line = lines[key]
    text = dict(json.loads(line)["segments"])[segment]
    pair = json.dumps([segment, text], ensure_ascii=False, separators=(",", ":"))
    ref = dict(inputId=key, inputDigest=digest(line), segmentId=segment,
               segmentDigest=digest(pair))
    same(source, dict(ref=ref, text=text, **binding), "SOURCE")


def verify(probe):
    lines = {json.loads(line)["id"]: line for line in
             (ROOT / "eval/inputs.jsonl").read_text(encoding="utf8").splitlines()}
    report = json.loads(subprocess.check_output([sys.executable, "-B", str(probe)]))
    require(report["simulated"] is True and report["reviewOnly"] is True
            and report["written"] is False, "SCOPE")
    same(report["rejections"], ["staleRevision", "staleTranscript"], "STALE")
    select, defer, swap = report["examples"]
    for example, key, choice, segments in [
        (select, "E03", "select", "ab"), (defer, "E03", "defer", "ab"),
        (swap, "E02", "reorder", "ad"),
    ]:
        proposal = example["proposal"]
        require(proposal["inputId"] == key and proposal["answer"]["choice"] == choice, "CHOICE")
        for source, segment in zip(example["sources"], segments, strict=True):
            binding = proposal["bindings"][segment]
            check_source(source, key, segment, lines, binding)
            for field in ("inputDigest", "segmentDigest"):
                bad = deepcopy(source)
                bad["ref"][field] = "0" * 64
                try:
                    check_source(bad, key, segment, lines, binding)
                except ValueError as exc:
                    require(str(exc) == "SOURCE", "UNEXPECTED")
                else:
                    raise AssertionError("accepted altered reference")
    require(all(s["clipId"] is None for x in (select, defer) for s in x["sources"]), "CLIP")
    same(select["after"], dict(order=["a"], drop=["b"], review=[]), "SELECT")
    same(defer["after"], defer["before"], "DEFER")
    same(defer["pending"], ["review:a+b"], "PENDING")
    same(swap["before"]["order"], ["a", "b", "d"], "BEFORE")
    same(swap["after"], dict(order=["d", "b", "a"], drop=["c"], review=[]), "REORDER")
    same(swap["clipOrder"], ["clip-91", "clip-25", "clip-17"], "CLIP")
    same(swap["pending"], ["order:b+d"], "PENDING")
    print("E02/E03: 3 text previews, 6 whole utterances, 12 altered digests rejected")


if __name__ == "__main__":
    verify(Path(sys.argv[1]).resolve())
