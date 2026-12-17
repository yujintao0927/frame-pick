"""Only the local E01 caption trial. No jobs, HTTP or filesystem access."""
from hashlib import sha256
from json import dumps
import re

from e01_checks import require, same


def plan_id(binding):
    raw = dumps(binding, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(raw.encode("utf8")).hexdigest()


def binding_for(data, row, project, captions):
    references = [project.get("caption", cue) if cue["id"] == "pdf" else cue for cue in captions["references"]]
    text = {cue["id"]: cue["displayText"] for cue in references}
    cues = captions["plans"]["r2-regular"]["visible"]
    frames = {cue["id"]: cue["frames"] for cue in cues}
    require(row["displayText"] == text["pdf"] and row["lines"].keys() == frames.keys(), "TEXT")
    visible = []
    for cue in cues:
        lines = row["lines"][cue["id"]]
        require(isinstance(lines, list) and all(isinstance(line, str) and line for line in lines)
                and "".join(lines) == text[cue["id"]], "TEXT")
        visible.append(dict(cue, lines=lines))
    same(row["observedFrames"], frames, "FRAMES")
    require(row["pcmSHA256"] == data["base"]["pcmSHA256"], "AUDIO")
    return dict(project=project, base=data["base"], profile=data["profile"],
                words=captions["words"], references=references, visible=visible)


def check_caption_trial(data, e01, captions, history):
    base, profile, runs = data["base"], data["profile"], data["runs"]
    require(data["projectId"] == e01["editedProject"]["projectId"] and data["simulated"] is True
            and data["reviewOnly"] is True and len(runs) == 3, "SCOPE")
    require(re.fullmatch("[0-9a-f]{64}", base["sha256"]), "BASE")
    same(base, dict(artifactId="clean-r2", revision="r2", frames=275, samples=528000,
         sha256=base["sha256"], pcmSHA256=captions["pcmSHA256"]["r2-regular"]), "BASE")
    require(re.fullmatch("[0-9a-f]{64}", profile["fontSHA256"]), "PROFILE")
    same(profile, dict(profileRef="mock-footer-180p25-v1", engineVersion="37eabea", mode="export",
         width=320, height=180, fps=25, styleRef="mock-footer-v1", fontSHA256=profile["fontSHA256"],
         fontPx=15, crf=16), "PROFILE")

    for row, target in zip(runs, history["renders"]):
        rev = target["revision"]
        project = e01["editedProject"] if rev == "r2" else history[rev]
        job = "trial-" + rev
        require(all(row[k] == target[k] for k in ("revision", "baseVideoRevision", "mediaCase"))
                and row["jobId"] == job and row["profileRef"] == profile["profileRef"], "BINDING")
        plan = plan_id(binding_for(data, row, project, captions))
        require(row["planId"] == plan, "PLAN")
        result = row["result"]
        seq, digest = result["seq"], result["sha256"]
        require(type(seq) is int and 0 < seq < 2**53 and re.fullmatch("[0-9a-f]{64}", digest)
                and digest != base["sha256"], "RESULT")
        same(result, dict(jobId=job, revision=rev, baseRevision=rev, planId=plan, profileRef=profile["profileRef"],
             seq=seq, state="succeeded", stage="verify", artifactId=job, sha256=digest), "RESULT")
        same(row["download"], {"artifactId": job, "X-Revision": rev, "ETag": f'"{digest}"',
                               "sha256": digest}, "DOWNLOAD")

    # Even matching download metadata cannot make the old pixels show a new glyph.
    require(runs[1]["result"]["sha256"] not in {runs[i]["result"]["sha256"] for i in (0, 2)}, "CONTENT")
    view = data["view"]
    same(view, dict(revision="r4", jobId="trial-r4", seq=2), "CURSOR")
    same(data["arrivals"], [1, 2, 0, 2], "CURSOR")
    accepted, seq = [], view["seq"]
    for position, index in enumerate(data["arrivals"]):
        event = runs[index]["result"]
        if (event["revision"] == view["revision"] and event["jobId"] == view["jobId"]
                and event["seq"] > seq):
            seq = event["seq"]
            accepted.append(position)
    require(accepted == [1], "CURSOR")
    same(data["accepted"], accepted, "CURSOR")
