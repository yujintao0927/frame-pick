"""Compare a local media-engine 37eabea run with the E01 caption fixture."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from caption_checks import check_captions, project_cues
from e01_checks import check_e01, require, same

ROOT = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def pcm(path):
    return subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-xerror",
                                    "-protocol_whitelist", "file", "-i", str(path),
                                    "-map", "0:a:0", "-f", "f32le", "-"])


def verify(report_path, evidence):
    sample, e01 = read(ROOT / "captions.json"), read(ROOT / "e01.json")
    check_e01(e01)
    check_captions(sample, e01)
    report = read(report_path)
    require(report["simulated"] is True, "SCOPE")
    for project, variants in [(e01["project"], ("regular", "cross")),
                              (e01["editedProject"], ("regular", "cross", "corrected"))]:
        rev = project["revision"]
        same(read(evidence / rev / "project.json"), project, rev + " E01 project")
        video = evidence / rev / "render" / "video.mp4"
        baseline = pcm(video)
        samples = sum(c["outUs"] - c["inUs"] for c in project["clips"]) * 48000 // 1000000
        require(len(baseline) == samples * 4, rev + " samples")
        digest = sha256(baseline).hexdigest()
        same(report["baselines"][rev], dict(samples=samples, pcmSHA256=digest,
             sha256=sha256(video.read_bytes()).hexdigest()), rev + " baseline")
        for variant in variants:
            name = rev + "-" + variant
            case = report["cases"][name]
            cross = variant == "cross"
            words, cues = sample["words"], sample["references"]
            if cross:
                words = sample["cross"]["words"] + [w for w in words if w["transcriptRef"] != "mock-a"]
                cues = sample["cross"]["references"] + [c for c in cues if c["clipId"] != "a"]
            plan = project_cues(project, words, cues, cross)
            if variant == "corrected":
                cues = [sample["corrected"]["reference"] if c["id"] == "pdf" else c for c in cues]
            same(case["words"], words, name + " words")
            by_id = {c["id"]: c for c in cues}
            expected = {v["id"]: v["frames"] for v in plan["visible"]}
            plan["visible"] = [{**by_id[v["id"]], **v} for v in plan["visible"]]
            actual = case["plan"]
            # Line wrapping and pixel recognition are tested by the media experiment.
            visible = [{k: v for k, v in row.items() if k != "lines"} for row in actual["visible"]]
            same(dict(actual, visible=visible), dict(plan, references=cues, reviewOnly=True), name + " plan")
            for mode in ("preview", "export"):
                label = name + "-" + mode
                same(case[mode]["observedFrames"], expected, label + " frames")
                require(case[mode]["pcmSHA256"] == digest, label + " reported PCM")
                require(pcm(report_path.parent / (label + ".mp4")) == baseline, label + " decoded PCM")
        print(f"{rev}: {len(variants)} plans, {2 * len(variants)} outputs, {samples} samples each, PCM {digest}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("evidence", type=Path, help="original E01 evidence directory with r1/ and r2/")
    args = parser.parse_args()
    verify(args.report, args.evidence)
