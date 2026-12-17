"""Isolated command-line caption trial inputs from a disposable E01 PostgreSQL.

Only local synthetic E01 data is used. No HTTP route is added and normal exports
still accept only r1/r2. The generated directory contains one unlabelled base
video (the registered r2 artifact) and one JSON request per subtitle revision.
"""
import argparse
from contextlib import ExitStack, contextmanager
from copy import deepcopy
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from uuid import uuid4

from fastapi.testclient import TestClient

import projects
from processing import Refused
from service import connect, digest
from temporary import HERE, database

ROOT = Path(__file__).resolve().parents[3]
_configured = os.environ.get("FP_TRIAL_CONTRACTS")
if not _configured and os.environ.get("FP_CAPTION_HISTORY"):
    _configured = Path(os.environ["FP_CAPTION_HISTORY"]).parent
CONTRACTS = Path(_configured or ROOT / "architecture/contracts").resolve()
PROJECT = "synthetic-E01"
REVISIONS = ("r4", "r3", "r2")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")
HEX64 = re.compile(r"[0-9a-f]{64}")
REQUEST_KEYS = {
    "schemaVersion", "projectId", "simulated", "reviewOnly", "jobId",
    "revision", "baseVideoRevision", "sourceArtifactId", "planId",
    "profileRef", "mediaCase", "displayText", "lines", "observedFrames",
    "pcmSHA256", "project", "base", "profile", "words", "references",
    "visible", "baseVideo",
}
RECEIPT_KEYS = {
    "revision", "baseVideoRevision", "jobId", "planId", "profileRef",
    "mediaCase", "displayText", "lines", "observedFrames", "pcmSHA256",
    "sourceArtifactId", "result",
}
RESULT_KEYS = {
    "jobId", "revision", "baseRevision", "planId", "profileRef", "seq",
    "state", "stage", "artifactId", "sha256",
}


def plan_id(binding):
    raw = json.dumps(binding, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf8")).hexdigest()


def _binding_for(row, project, trial, captions):
    references = [
        deepcopy(project.get("caption", cue) if cue["id"] == "pdf" else cue)
        for cue in captions["references"]
    ]
    text = {cue["id"]: cue["displayText"] for cue in references}
    frames = {cue["id"]: cue["frames"] for cue in captions["plans"]["r2-regular"]["visible"]}
    if row["displayText"] != text["pdf"] or set(row["lines"]) != set(frames):
        raise ValueError("TEXT")
    visible = []
    for cue in captions["plans"]["r2-regular"]["visible"]:
        lines = row["lines"][cue["id"]]
        if (not isinstance(lines, list) or not lines
                or not all(isinstance(line, str) and line for line in lines)
                or "".join(lines) != text[cue["id"]]):
            raise ValueError("TEXT")
        visible.append(dict(id=cue["id"], projectUs=deepcopy(cue["projectUs"]),
                            frames=deepcopy(cue["frames"]), lines=deepcopy(lines)))
    if row["observedFrames"] != frames:
        raise ValueError("FRAMES")
    if row["pcmSHA256"] != trial["base"]["pcmSHA256"]:
        raise ValueError("AUDIO")
    return dict(project=deepcopy(project), base=deepcopy(trial["base"]),
                profile=deepcopy(trial["profile"]), words=deepcopy(captions["words"]),
                references=references, visible=visible)


def contracts():
    """Load and self-check the adjacent architecture contracts (read-only)."""
    e01 = json.loads((CONTRACTS / "e01.json").read_text(encoding="utf8"))
    captions = json.loads((CONTRACTS / "captions.json").read_text(encoding="utf8"))
    history = json.loads((CONTRACTS / "caption-history.json").read_text(encoding="utf8"))
    trial = json.loads((CONTRACTS / "caption-trial.json").read_text(encoding="utf8"))
    if (trial.get("projectId") != PROJECT or trial.get("simulated") is not True
            or trial.get("reviewOnly") is not True):
        raise ValueError("SCOPE")
    if (e01["project"]["projectId"] != PROJECT or e01["editedProject"]["revision"] != "r2"
            or history.get("history") != ["r1", "r2", "r3", "r4"]
            or [row.get("revision") for row in trial["runs"]] != ["r2", "r3", "r4"]):
        raise ValueError("SNAPSHOTS")
    base = trial["base"]
    if (base["revision"] != "r2" or base["frames"] != 275 or base["samples"] != 528000
            or not HEX64.fullmatch(base["sha256"]) or not HEX64.fullmatch(base["pcmSHA256"])):
        raise ValueError("BASE")
    profile = trial["profile"]
    if (profile["profileRef"] != "mock-footer-180p25-v1" or profile["engineVersion"] != "37eabea"
            or profile["mode"] != "export" or (profile["width"], profile["height"]) != (320, 180)
            or profile["fps"] != 25 or profile["styleRef"] != "mock-footer-v1"
            or profile["fontPx"] != 15 or profile["crf"] != 16
            or not HEX64.fullmatch(profile["fontSHA256"])):
        raise ValueError("PROFILE")
    for row in trial["runs"]:
        rev = row["revision"]
        if row["baseVideoRevision"] != "r2" or row["profileRef"] != profile["profileRef"]:
            raise ValueError("BINDING")
        project = e01["editedProject"] if rev == "r2" else history[rev]
        binding = _binding_for(row, project, trial, captions)
        if plan_id(binding) != row["planId"]:
            raise ValueError("PLAN")
        result = row["result"]
        if (result["jobId"] != "trial-" + rev or result["revision"] != rev
                or result["baseRevision"] != rev or result["planId"] != row["planId"]
                or result["profileRef"] != profile["profileRef"]
                or type(result["seq"]) is not int or not 0 < result["seq"] < 2**53
                or result["state"] != "succeeded" or result["stage"] != "verify"
                or result["artifactId"] != result["jobId"]
                or not HEX64.fullmatch(result["sha256"]) or result["sha256"] == base["sha256"]):
            raise ValueError("RESULT")
    return dict(trial=trial, history=history, e01=e01, captions=captions)


def _contract_row(inputs, revision):
    return next(row for row in inputs["trial"]["runs"] if row["revision"] == revision)


def _expected_snapshot(inputs, revision):
    if revision == "r1":
        return inputs["e01"]["project"]
    return inputs["e01"]["editedProject"] if revision == "r2" else inputs["history"][revision]


def _require(condition, code):
    if not condition:
        raise Refused(code)


def _validate_evidence(evidence, source, epoch, data_digest, refs, snapshot,
                       audit, inputs):
    base = inputs["trial"]["base"]
    _require(isinstance(evidence, dict), "BASE_EVIDENCE")
    _require(evidence.get("jobId") == source and evidence.get("revision") == "r2"
             and evidence.get("sha256") == data_digest
             and type(evidence.get("epoch")) is int and evidence["epoch"] == epoch
             and isinstance(evidence.get("planId"), str) and evidence["planId"],
             "BASE_EVIDENCE")
    ordered = [refs[clip["assetId"]] for clip in snapshot["clips"]]
    _require(evidence.get("bindings") == ordered, "BASE_EVIDENCE")
    _require(evidence.get("current") == audit, "BASE_EVIDENCE")
    duration = sum(clip["outUs"] - clip["inUs"] for clip in snapshot["clips"])
    frames = (duration * 25 + 999999) // 1000000
    samples = (duration * 48000 + 999999) // 1000000
    _require((duration, frames, samples) == (11000000, base["frames"], base["samples"]),
             "BASE_EVIDENCE")
    assets = [item["assetId"] for item in ordered]
    render, verify = evidence.get("renderResult"), evidence.get("verifyResult")
    for result, stage in ((render, "render"), (verify, "verify")):
        _require(isinstance(result, dict) and result.get("jobId") == source
                 and result.get("epoch") == epoch and result.get("stage") == stage
                 and result.get("type") == "result"
                 and result.get("engineVersion") == "synthetic-2"
                 and result.get("durationUs") == duration
                 and result.get("digestRef") == data_digest, "BASE_EVIDENCE")
    _require(render.get("outputRef") == "video.mp4" and render.get("assetIds") == assets,
             "BASE_EVIDENCE")
    _require(verify.get("assetIds") == ["rendered"] and verify.get("frames") == frames
             and verify.get("samples") == samples, "BASE_EVIDENCE")


def publish(db, inputs, source, folder):
    """Validate the registered r2 base and fixed r2/r3/r4 snapshots, then emit inputs."""
    if inputs is None:
        inputs = contracts()
    folder = Path(folder)
    if not isinstance(source, str) or not source:
        raise Refused("BASE_ARTIFACT")
    trial, history, e01, captions = (inputs["trial"], inputs["history"],
                                     inputs["e01"], inputs["captions"])

    # Read all three immutable snapshots from the supplied transaction/connection.
    rows = db.execute(
        "SELECT id,snapshot,refs FROM revisions WHERE id = ANY(%s)",
        (["r2", "r3", "r4"],)).fetchall()
    revisions = {row[0]: (row[1], row[2]) for row in rows}
    if set(revisions) != {"r2", "r3", "r4"}:
        raise Refused("SNAPSHOTS")
    for rev in ("r2", "r3", "r4"):
        snapshot, refs = revisions[rev]
        if snapshot != _expected_snapshot(inputs, rev):
            raise Refused("SNAPSHOT_CHANGED")
        if not isinstance(refs, dict) or not refs:
            raise Refused("REFS_CHANGED")
    r2_snapshot, r2_refs = revisions["r2"]
    if any(revisions[rev][1] != r2_refs for rev in ("r3", "r4")):
        raise Refused("REFS_CHANGED")
    expected_sources = [clip["assetId"] for clip in r2_snapshot["clips"]]
    if sorted(r2_refs) != sorted(expected_sources) or len(set(expected_sources)) != len(expected_sources):
        raise Refused("REFS_CHANGED")

    # Per-source authorization, permission version, verification epoch and digest.
    audit = []
    current, _data = projects.sources(db, sorted(r2_refs), audit)
    if current != r2_refs:
        raise Refused("SOURCE_CHANGED")

    # Registered r2 artifact and its authoritative evidence/receipt.
    row = db.execute(
        "SELECT revision,state,epoch,result,digest,evidence,snapshot,refs "
        "FROM exports WHERE id=%s", (source,)).fetchone()
    if not row:
        raise Refused("BASE_ARTIFACT")
    revision, state, epoch, result, checksum, evidence, exp_snapshot, exp_refs = row
    if revision != "r2" or state != "succeeded" or not isinstance(result, (bytes, bytearray)):
        raise Refused("BASE_ARTIFACT")
    if exp_snapshot != r2_snapshot or exp_refs != r2_refs:
        raise Refused("BASE_ARTIFACT")
    data = bytes(result)
    actual = digest(data)
    if actual != checksum or actual != trial["base"]["sha256"]:
        raise Refused("BASE_DIGEST")
    if not isinstance(evidence, dict) or evidence.get("epoch") != epoch:
        raise Refused("BASE_EVIDENCE")
    _validate_evidence(evidence, source, epoch, actual, r2_refs, r2_snapshot,
                       audit, inputs)

    # Build all requests before touching the filesystem; refusal leaves no output.
    requests = {}
    for rev in REVISIONS:
        snapshot, _ = revisions[rev]
        contract_row = _contract_row(inputs, rev)
        binding = _binding_for(contract_row, snapshot, trial, captions)
        pid = plan_id(binding)
        if binding["project"] != snapshot or pid != contract_row["planId"]:
            raise Refused("PLAN_MISMATCH")
        job_id = f"trial-{rev}-{source}"
        if not IDENTIFIER.fullmatch(job_id):
            raise Refused("BASE_ARTIFACT")
        requests[rev] = {
            "schemaVersion": 1,
            "projectId": PROJECT,
            "simulated": True,
            "reviewOnly": True,
            "jobId": job_id,
            "revision": rev,
            "baseVideoRevision": "r2",
            "sourceArtifactId": source,
            "planId": pid,
            "profileRef": trial["profile"]["profileRef"],
            "mediaCase": contract_row["mediaCase"],
            "displayText": contract_row["displayText"],
            "lines": deepcopy(contract_row["lines"]),
            "observedFrames": deepcopy(contract_row["observedFrames"]),
            "pcmSHA256": contract_row["pcmSHA256"],
            "project": deepcopy(binding["project"]),
            "base": deepcopy(binding["base"]),
            "profile": deepcopy(binding["profile"]),
            "words": deepcopy(binding["words"]),
            "references": deepcopy(binding["references"]),
            "visible": deepcopy(binding["visible"]),
            "baseVideo": "base.mp4",
        }

    folder.mkdir(parents=True, exist_ok=False)
    try:
        (folder / "base.mp4").write_bytes(data)
        for rev in REVISIONS:
            (folder / (rev + ".json")).write_text(
                json.dumps(requests[rev], ensure_ascii=False, indent=2) + "\n",
                encoding="utf8")
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return requests


def verify(request, receipt, checksum):
    """Validate one rendered trial receipt against its request and file digest."""
    inputs = contracts()
    trial, captions = inputs["trial"], inputs["captions"]
    if not isinstance(request, dict) or set(request) != REQUEST_KEYS:
        raise ValueError("INVALID_REQUEST")
    if (request["schemaVersion"] != 1 or request["projectId"] != PROJECT
            or request["simulated"] is not True or request["reviewOnly"] is not True
            or request["baseVideoRevision"] != "r2" or request["baseVideo"] != "base.mp4"):
        raise ValueError("INVALID_REQUEST")
    rev = request["revision"]
    if rev not in ("r2", "r3", "r4") or request["project"] != _expected_snapshot(inputs, rev):
        raise ValueError("INVALID_REQUEST")
    if (request["project"]["revision"] != rev or request["base"] != trial["base"]
            or request["profile"] != trial["profile"]
            or request["profileRef"] != trial["profile"]["profileRef"]
            or request["words"] != captions["words"]):
        raise ValueError("INVALID_REQUEST")
    if not isinstance(request["jobId"], str) or not IDENTIFIER.fullmatch(request["jobId"]):
        raise ValueError("INVALID_REQUEST")
    if not isinstance(request["sourceArtifactId"], str) or not request["sourceArtifactId"]:
        raise ValueError("INVALID_REQUEST")
    row = _contract_row(inputs, rev)
    binding = _binding_for(row, request["project"], trial, captions)
    if (binding["references"] != request["references"] or binding["visible"] != request["visible"]
            or request["lines"] != row["lines"] or request["observedFrames"] != row["observedFrames"]
            or request["displayText"] != row["displayText"]
            or request["mediaCase"] != row["mediaCase"]
            or request["pcmSHA256"] != row["pcmSHA256"]):
        raise ValueError("REQUEST_CONTENT")
    binding = {key: request[key] for key in
               ("project", "base", "profile", "words", "references", "visible")}
    if (plan_id(binding) != request["planId"] or request["planId"] != row["planId"]):
        raise ValueError("PLAN")
    if not isinstance(checksum, str) or not HEX64.fullmatch(checksum):
        raise ValueError("DIGEST")
    if not isinstance(receipt, dict) or not RECEIPT_KEYS <= set(receipt) \
            or set(receipt) - RECEIPT_KEYS - {"download"}:
        raise ValueError("INVALID_RECEIPT")
    for key in RECEIPT_KEYS - {"result"}:
        if receipt[key] != request[key]:
            raise ValueError(key)
    result = receipt["result"]
    if not isinstance(result, dict) or set(result) != RESULT_KEYS:
        raise ValueError("RESULT")
    if (result["jobId"] != request["jobId"] or result["artifactId"] != request["jobId"]
            or result["revision"] != rev or result["baseRevision"] != rev
            or result["planId"] != request["planId"]
            or result["profileRef"] != request["profileRef"]
            or type(result["seq"]) is not int or not 0 < result["seq"] < 2**53
            or result["state"] != "succeeded" or result["stage"] != "verify"):
        raise ValueError("RESULT")
    if (not isinstance(result["sha256"], str) or not HEX64.fullmatch(result["sha256"])
            or result["sha256"] != checksum or result["sha256"] != row["result"]["sha256"]
            or result["sha256"] == trial["base"]["sha256"]):
        raise ValueError("DIGEST")
    if "download" in receipt:
        download = receipt["download"]
        expected = {"artifactId": result["artifactId"], "X-Revision": rev,
                    "ETag": '"' + checksum + '"', "sha256": checksum}
        if download != expected:
            raise ValueError("DOWNLOAD")
    return dict(revision=rev, jobId=request["jobId"], planId=request["planId"],
                artifactId=result["artifactId"], sha256=checksum,
                sourceArtifactId=request["sourceArtifactId"])


def ordinary(path):
    """Write a read-only registration ledger and return the registered r2 artifact ID."""
    path = Path(path)
    with connect() as db:
        db.read_only = True
        rows = db.execute(
            "SELECT revision,id AS job_id,epoch,state,count(result) AS registered,"
            "count(digest) AS hashes,count(evidence) AS receipts "
            "FROM exports GROUP BY revision,id,epoch,state ORDER BY revision,id").fetchall()
    if (len(rows) != 2 or [row[0] for row in rows] != ["r1", "r2"]
            or any(row[3] != "succeeded" or tuple(row[4:]) != (1, 1, 1) for row in rows)):
        raise ValueError("Ordinary exports must contain only registered r1 and r2")
    with path.open("w", encoding="utf8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["revision", "job_id", "epoch", "state", "registered", "hashes", "receipts"])
        writer.writerows(rows)
    return rows[1][1]


def _media_command():
    worker, python = os.environ.get("FP_MEDIA_WORKER"), os.environ.get("FP_MEDIA_PYTHON")
    if not worker or not python:
        raise RuntimeError("FP_MEDIA_WORKER and FP_MEDIA_PYTHON are required")
    worker_path, python_path = Path(worker).resolve(strict=True), Path(python).resolve(strict=True)
    if worker_path.name != "worker.py" or not python_path.is_file():
        raise RuntimeError("Invalid media worker configuration")
    return [str(python_path), "-B", str(worker_path)]


def _sources_dir(stack):
    configured = os.environ.get("FP_E01_SOURCES")
    if configured:
        folder = Path(configured)
        if (folder / "manifest.json").is_file():
            return folder
    python = os.environ.get("FP_MEDIA_PYTHON")
    if not python:
        raise RuntimeError("FP_MEDIA_PYTHON is required to generate synthetic sources")
    parent = Path(tempfile.mkdtemp(prefix="fp-trial-sources-"))
    stack.callback(shutil.rmtree, parent, ignore_errors=True)
    dest = parent / "sources"
    generator = ROOT / "media-engine/experiments/media-engine/e01/generate.py"
    subprocess.run([str(Path(python).resolve(strict=True)), "-B", str(generator), str(dest)],
                   check=True, timeout=240)
    return dest


def _seed_sources(db, folder):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    if manifest.get("id") != "E01" or set(manifest.get("sources", {})) != set("abcdefghij"):
        raise ValueError("Expected synthetic E01 sources")
    for key in sorted(manifest["sources"]):
        info = manifest["sources"][key]
        data = (folder / info["ref"]).read_bytes()
        checksum = digest(data)
        if checksum != info["digestRef"] or info["durationUs"] != 2000000:
            raise ValueError("Synthetic source digest mismatch")
        upload = "trial-upload-" + key
        asset = uuid4().hex
        db.execute("INSERT INTO uploads(id,owner,project,size,digest,state,current_job,original) "
                   "VALUES (%s,'alice',%s,%s,%s,'ready',NULL,%s)",
                   (upload, PROJECT, len(data), checksum, data))
        db.execute("INSERT INTO sources(source,upload,expected,duration) "
                   "VALUES (%s,%s,%s,%s)", (key, upload, checksum, info["durationUs"]))
        db.execute("INSERT INTO assets(id,upload,verification,epoch) "
                   "VALUES (%s,%s,'succeeded',1)", (asset, upload))
    return manifest["sources"]


@contextmanager
def session(out):
    """Run real E01 generate/edit/export r1,r2 and subtitle r3,r4 in disposable PostgreSQL."""
    out = Path(out)
    if not out.is_dir():
        raise ValueError("Session evidence directory must already exist")
    ordinary_dir = out / "ordinary"
    receipts_dir = out / "receipts"
    ordinary_dir.mkdir(exist_ok=False)
    old_env = {key: os.environ.get(key) for key in ("FP_EXPERIMENT_DB", "FP_RECEIPTS")}
    try:
        with ExitStack() as stack:
            runtime = Path(tempfile.mkdtemp(prefix="fp-trial-runtime-"))
            stack.callback(shutil.rmtree, runtime, ignore_errors=True)
            sources = _sources_dir(stack)
            command = _media_command()
            dsn = stack.enter_context(database(runtime))
            os.environ["FP_EXPERIMENT_DB"] = dsn
            os.environ["FP_RECEIPTS"] = str(receipts_dir)
            with connect() as db:
                db.execute((HERE / "e01.sql").read_text(encoding="utf8"))
            with connect() as db:
                manifest = _seed_sources(db, sources)
            receipts_dir.mkdir()
            inputs = contracts()
            previous_manifest = projects.app.state._state.get("manifest")
            projects.app.state.manifest = manifest
            stack.callback(lambda: projects.app.state._state.update(
                {"manifest": previous_manifest}) if previous_manifest is not None
                else projects.app.state._state.pop("manifest", None))
            client = stack.enter_context(TestClient(projects.app))
            generated = client.post(projects.P + "/generate", json={})
            if generated.status_code != 200 or generated.json() != inputs["e01"]["project"]:
                raise RuntimeError("B1 generation did not match contract")
            exports = {}
            for rev in ("r1", "r2"):
                if rev == "r2":
                    edited = client.post(
                        projects.P + "/edits", json=inputs["e01"]["edit"],
                        headers={"Idempotency-Key": "trial-cut"})
                    if edited.status_code != 200 or edited.json() != inputs["e01"]["receipt"]:
                        raise RuntimeError("E01 cut did not match contract")
                body = dict(kind="export", baseRevision=rev)
                queued = client.post(projects.P + "/jobs", json=body,
                                     headers={"Idempotency-Key": "trial-" + rev})
                if queued.status_code != 202:
                    raise RuntimeError("Ordinary export was not queued")
                job_id = queued.json()["jobId"]
                projects.run_export(command, receipts_dir)
                job = client.get(projects.P + "/jobs/" + job_id).json()
                if job.get("state") != "succeeded" or job.get("artifactId") != job_id:
                    raise RuntimeError(f"Ordinary export failed: {job}")
                artifact = client.get(projects.P + "/artifacts/" + job_id)
                if (artifact.status_code != 200 or digest(artifact.content) != job["sha256"]
                        or artifact.headers.get("X-Revision") != rev):
                    raise RuntimeError("Ordinary artifact response mismatch")
                if rev == "r2" and job["sha256"] != inputs["trial"]["base"]["sha256"]:
                    raise RuntimeError("Registered r2 base differs from trial contract")
                snapshot = client.get(projects.P + "/revisions/" + rev).json()
                if snapshot != _expected_snapshot(inputs, rev):
                    raise RuntimeError("Fixed revision snapshot mismatch")
                (ordinary_dir / (rev + ".mp4")).write_bytes(artifact.content)
                (ordinary_dir / (rev + ".json")).write_text(json.dumps(
                    dict(job=job, project=snapshot), ensure_ascii=False, indent=2) + "\n",
                    encoding="utf8")
                with connect() as db:
                    evidence = db.execute(
                        "SELECT evidence FROM exports WHERE id=%s", (job_id,)).fetchone()[0]
                (ordinary_dir / (rev + "-receipt.json")).write_text(
                    json.dumps(evidence, ensure_ascii=False), encoding="utf8")
                exports[rev] = job

            for key, body_name, receipt_name in (
                    ("trial-save-pdf", "save", "saveReceipt"),
                    ("trial-undo-pdf", "undo", "undoReceipt")):
                response = client.post(projects.P + "/edits", json=inputs["history"][body_name],
                                       headers={"Idempotency-Key": key})
                if (response.status_code != 200
                        or response.json() != inputs["history"][receipt_name]):
                    raise RuntimeError("Caption history step failed")
            head = client.get(projects.P).json()
            if head != inputs["history"]["r4"]:
                raise RuntimeError("Head revision is not r4")

            rejected = []
            for rev in ("r3", "r4"):
                response = client.post(
                    projects.P + "/jobs", json=dict(kind="export", baseRevision=rev),
                    headers={"Idempotency-Key": "trial-reject-" + rev})
                if (response.status_code != 422
                        or response.json().get("code") != "INVALID_EXPORT"
                        or "jobId" in response.json() or "artifactId" in response.json()):
                    raise RuntimeError("Ordinary r3/r4 export must stay 422")
                rejected.append(dict(revision=rev, status=422, code="INVALID_EXPORT"))

            with connect() as db:
                rows = db.execute("SELECT revision,id,state FROM exports ORDER BY revision,id").fetchall()
                if [(row[0], row[2]) for row in rows] != [("r1", "succeeded"), ("r2", "succeeded")]:
                    raise RuntimeError("Only r1/r2 ordinary exports may be registered")
                fixed = {row[0]: row[1] for row in db.execute(
                    "SELECT id,snapshot FROM revisions WHERE id IN ('r2','r3','r4')").fetchall()}
                if any(fixed.get(rev) != _expected_snapshot(inputs, rev)
                       for rev in ("r2", "r3", "r4")):
                    raise RuntimeError("Fixed snapshot mismatch")
            info = dict(exports=exports, rejected=rejected, head="r4", sources=str(sources))
            (ordinary_dir / "summary.json").write_text(json.dumps(
                dict(exports=exports, rejected=rejected, head="r4"),
                ensure_ascii=False, indent=2) + "\n", encoding="utf8")
            yield info
    finally:
        for key, value in old_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _inputs_command(out, sources):
    out = Path(out)
    if out.exists():
        raise ValueError("Output directory must not exist")
    with tempfile.TemporaryDirectory(prefix="fp-trial-evidence-") as work:
        evidence = Path(work)
        with session_with_sources(evidence, sources):
            before = evidence / "ordinary-ledger-before.csv"
            after = evidence / "ordinary-ledger-after.csv"
            with connect() as db:
                source = ordinary(before)
                requests = publish(db, contracts(), source, out)
            ordinary(after)
            if after.read_bytes() != before.read_bytes():
                raise RuntimeError("Trial inputs changed ordinary exports")
    return dict(output=str(out.resolve()), sourceArtifactId=source,
                files=sorted(path.name for path in out.iterdir()),
                plans={rev: requests[rev]["planId"] for rev in REVISIONS})


@contextmanager
def session_with_sources(out, sources=None):
    old = os.environ.get("FP_E01_SOURCES")
    if sources:
        os.environ["FP_E01_SOURCES"] = str(Path(sources).resolve())
    try:
        with session(out) as info:
            yield info
    finally:
        if sources:
            if old is None:
                os.environ.pop("FP_E01_SOURCES", None)
            else:
                os.environ["FP_E01_SOURCES"] = old


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    generate = sub.add_parser("inputs", help="Generate base.mp4 and r2/r3/r4 JSON")
    generate.add_argument("output", type=Path, help="New directory for trial inputs")
    generate.add_argument("--sources", type=Path,
                          help="Existing synthetic E01 source directory (manifest.json + MOV)")
    check = sub.add_parser("verify", help="Verify a trial receipt JSON against a request")
    check.add_argument("request", type=Path)
    check.add_argument("receipt", type=Path)
    check.add_argument("--video", type=Path, help="Rendered MP4; defaults to receipt result sha")
    args = parser.parse_args(argv)
    if args.command == "inputs":
        result = _inputs_command(args.output, args.sources)
    else:
        request = json.loads(args.request.read_text(encoding="utf8"))
        receipt = json.loads(args.receipt.read_text(encoding="utf8"))
        checksum = digest(args.video.read_bytes()) if args.video else receipt["result"]["sha256"]
        result = verify(request, receipt, checksum)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
