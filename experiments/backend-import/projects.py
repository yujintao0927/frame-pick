"""Single-owner E01 experiment. Routes installed only by the loopback launcher."""
from contextlib import contextmanager
import json
import logging
import os
import re
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from fastapi import Request, Response
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from processing import Refused, render_verified, verified
from service import app, connect, digest, reject, verification_receipt

PROJECT = "synthetic-E01"
P = "/api/v1/projects/" + PROJECT
DIRECTOR = Path(__file__).resolve().parents[3] / "ai-director/experiments/ai-director/e01.py"


def sources(db, ids, audit=None):
    with db.cursor(row_factory=dict_row) as cur:
        rows = cur.execute("""
            SELECT s.source,s.can_read,s.can_render,s.expected,s.version,s.duration,u.original,u.digest,
                   a.id,a.verification,a.epoch,a.error,a.error IS NOT NULL AS has_error
            FROM sources s JOIN uploads u ON u.id=s.upload JOIN assets a ON a.upload=u.id
            WHERE s.source=ANY(%s) AND s.can_read AND s.can_render AND u.state='ready'
              AND u.owner='alice' AND u.project=%s
            ORDER BY s.source FOR UPDATE OF s,u,a
        """, (ids, PROJECT)).fetchall()
    if len(rows) != len(ids):
        raise Refused("SOURCE_NOT_AVAILABLE")
    data, refs = {}, {}
    for r in rows:
        if not verified(r["id"], verification_receipt(
                r["id"], r["verification"], r["error"], r["has_error"])):
            raise Refused("UNVERIFIED")
        if r["digest"] != r["expected"] or digest(r["original"]) != r["digest"]:
            raise Refused("DIGEST_MISMATCH")
        key = r["source"]
        data[key] = r["original"]
        refs[key] = dict(sourceId=key, assetId=r["id"], digestRef=r["digest"],
                         permissionVersion=r["version"], verificationEpoch=r["epoch"],
                         durationUs=r["duration"])
        if audit is not None:
            audit.append(dict(refs[key], canRead=r["can_read"], canRender=r["can_render"],
                              verification=verification_receipt(r["id"], r["verification"],
                                                                r["error"], r["has_error"])))
    return refs, data


def check_refs(db, refs, audit=None):
    current, data = sources(db, list(refs), audit)
    if current != refs:
        raise Refused("SOURCE_CHANGED")
    return data


@app.exception_handler(Refused)
async def blocked(request, exc):
    return reject(409, str(exc))


@app.post(P + "/generate")
def generate():
    with connect() as db:
        refs, _ = sources(db, list("abcdefghij"))
    imports = [{k: r[k] for k in ("sourceId","assetId","digestRef","durationUs")}
               for r in refs.values()]
    bindings = [dict(sourceId=k, assetId=r["assetId"],
                     digestRef=app.state.manifest[k]["digestRef"]) for k,r in refs.items()]
    child = subprocess.run([sys.executable, "-B", DIRECTOR],
                           input=json.dumps(dict(bindings=bindings, imports=imports)).encode(),
                           capture_output=True, timeout=10,
                           env={k: os.environ[k] for k in ("SystemRoot","TEMP","TMP") if k in os.environ})
    if child.returncode:
        return reject(422, "B1_REJECTED")
    reply = json.loads(child.stdout)
    project = reply["project"]
    clips = project["clips"]
    keys = [c["assetId"] for c in clips]
    if (project["projectId"] != PROJECT or project["revision"] != "r1"
            or len(set(keys)) != len(keys) or len(keys) != 6 or not set(keys) <= refs.keys()
            or any(c != dict(id=k, assetId=k, inUs=0, outUs=refs[k]["durationUs"],
                             startUs=i*2000000) for i,(k,c) in enumerate(zip(keys,clips)))
            or [dict(c, assetId=refs[c["assetId"]]["assetId"]) for c in clips] != reply["resolvedClips"]):
        raise Refused("INVALID_PROJECT")
    selected = {k: refs[k] for k in keys}
    with connect() as db:
        check_refs(db, refs)
        db.execute("INSERT INTO revisions(id,snapshot,refs) VALUES ('r1',%s,%s) "
                   "ON CONFLICT DO NOTHING", (Jsonb(project), Jsonb(selected)))
        if db.execute("SELECT snapshot,refs FROM revisions WHERE id='r1'").fetchone() != (project, selected):
            raise Refused("BASE_CHANGED")
    return project


@app.get(P)
def head():
    with connect() as db:
        row = db.execute("SELECT snapshot FROM revisions ORDER BY id DESC LIMIT 1").fetchone()
        return row[0] if row else reject(404, "PROJECT_NOT_GENERATED")


@app.get(P + "/revisions/{revision}")
def version(revision: str):
    with connect() as db:
        row = db.execute("SELECT snapshot FROM revisions WHERE id=%s", (revision,)).fetchone()
        return row[0] if row else reject(404, "NOT_FOUND")


# Immutable input from the simulated mock-h transcript. The r2 project itself
# has no caption field. Do not use a client's display text as the undo source.
MOCK_H = (
    ("check", 137000, 700000, "第三步，复查"),
    ("format", 700000, 930000, " PDF "),
    ("file", 930000, 1200000, "文牛"),
    ("open", 1200000, 1917000, "是否能打开。"),
)


def valid_edit(body):
    # Python equality alone accepts False == 0 == 0.0, including on replay.
    commands = body.get("commands")
    if (body.keys() != {"baseRevision", "groupId", "commands"}
            or not isinstance(body["baseRevision"], str)
            or not isinstance(commands, list) or len(commands) != 1
            or not isinstance(commands[0], dict)):
        return False
    cmd = commands[0]
    if cmd.get("op") == "correctCaption":
        return (cmd.keys() == {"op","captionId","clipId","transcriptRef","wordIds","displayText"}
                and isinstance(cmd["wordIds"], list)
                and all(isinstance(w, str) for w in cmd["wordIds"])
                and all(isinstance(cmd[k], str) for k in cmd.keys() - {"wordIds"}))
    return (cmd.keys() == {"op","clipId","fromSourceUs","toSourceUs"}
            and all(type(cmd[k]) is int for k in ("fromSourceUs","toSourceUs")))


def caption_edit(db, body, project, refs):
    base = body["baseRevision"]
    if base not in ("r2","r3"):
        return reject(422, "UNSUPPORTED_EDIT")
    parent = db.execute(
        "SELECT snapshot,refs FROM revisions WHERE id='r2' FOR SHARE").fetchone()
    if not parent:
        raise Refused("BASE_CHANGED")
    original, original_refs = parent
    matches = [c for c in original["clips"] if c["id"] == "h"]
    if (len(matches) != 1 or matches[0]["assetId"] != "h" or "h" not in refs
            or refs != original_refs or original["revision"] != "r2" or "caption" in original):
        raise Refused("BASE_CHANGED")
    clip = matches[0]
    if not clip["inUs"] <= MOCK_H[0][1] < MOCK_H[-1][2] <= clip["outUs"]:
        raise Refused("STALE_CAPTION")
    raw = dict(id="pdf", clipId=clip["id"], transcriptRef="mock-h",
               wordIds=[word[0] for word in MOCK_H], styleRef="mock-footer-v1",
               displayText="".join(word[3] for word in MOCK_H))
    corrected = dict(raw, displayText=raw["displayText"].replace("文牛", "文件"))
    if base == "r3":
        if project != dict(original, revision="r3", caption=corrected):
            raise Refused("BASE_CHANGED")
        revision, group, target = "r4", "undo-mock-pdf", raw
    else:
        revision, group, target = "r3", "mock-pdf", corrected
    expected = dict(op="correctCaption", captionId=target["id"], clipId=target["clipId"],
                    transcriptRef=target["transcriptRef"], wordIds=target["wordIds"],
                    displayText=target["displayText"])
    if body["groupId"] != group or body["commands"] != [expected]:
        return reject(422, "UNSUPPORTED_EDIT")
    offset = clip["startUs"] - clip["inUs"]
    span = [[offset + MOCK_H[0][1], offset + MOCK_H[-1][2]]]
    return dict(original, revision=revision, caption=target), dict(oldUs=span, newUs=span)


@app.post(P + "/edits")
def edit(request: Request, body: dict):
    key = request.headers.get("Idempotency-Key")
    if not key or not isinstance(body.get("groupId"), str) or not body["groupId"]:
        return reject(422, "KEY_REQUIRED")
    if not valid_edit(body):
        return reject(422, "UNSUPPORTED_EDIT")
    with connect() as db:
        # One project. Serialize all appends on its root, then read the latest committed head.
        if not db.execute("SELECT id FROM revisions WHERE id='r1' FOR UPDATE").fetchone():
            return reject(404, "PROJECT_NOT_GENERATED")
        old = db.execute("SELECT edit,receipt FROM revisions WHERE request_key=%s", (key,)).fetchone()
        if old:
            if body != old[0]:
                return reject(409, "KEY_CONFLICT")
            return old[1]
        base, project, refs = db.execute(
            "SELECT id,snapshot,refs FROM revisions ORDER BY id DESC LIMIT 1 FOR SHARE").fetchone()
        if body["baseRevision"] != base:
            return reject(409, "REVISION_CONFLICT", currentRevision=base)
        if body["commands"][0]["op"] == "correctCaption":
            change = caption_edit(db, body, project, refs)
            if isinstance(change, Response):
                return change
            project, invalidated = change
        elif (base == "r1" and body["commands"] == [dict(op="rippleDelete", clipId="a",
              fromSourceUs=0, toSourceUs=1000000)] and project["clips"][0]["id"] == "a"):
            clips = project["clips"]
            project["revision"] = "r2"
            clips[0]["inUs"] = 1000000
            for c in clips[1:]:
                c["startUs"] -= 1000000
            end = clips[-1]["startUs"] + clips[-1]["outUs"]
            invalidated = dict(oldUs=[[0,end+1000000]], newUs=[[0,end]])
        else:
            return reject(422, "UNSUPPORTED_EDIT")
        check_refs(db, refs)
        revision = project["revision"]
        receipt = dict(projectId=PROJECT, revision=revision, parentId=base, groupId=body["groupId"],
                       clipMap={c["id"]:[c["id"]] for c in project["clips"]}, orphanIds=[],
                       invalidated=invalidated, preview=dict(revision=revision, state="pending"))
        db.execute("INSERT INTO revisions VALUES (%s,%s,%s,%s,%s,%s)",
                   (revision, Jsonb(project), Jsonb(refs), key, Jsonb(body), Jsonb(receipt)))
        return receipt


@app.post(P + "/jobs", status_code=202)
def export(request: Request, body: dict):
    key = request.headers.get("Idempotency-Key")
    rev = body.get("baseRevision")
    if not key or body.get("kind") != "export" or rev not in ("r1","r2"):
        return reject(422, "INVALID_EXPORT")
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(2)")
        old = db.execute("SELECT id,request FROM exports WHERE request_key=%s", (key,)).fetchone()
        if old:
            if json.dumps(old[1], sort_keys=True) != json.dumps(body, sort_keys=True):
                return reject(409, "KEY_CONFLICT")
            job = old[0]
        else:
            # Take the revision lock before source locks, including the FK insert.
            row = db.execute("SELECT snapshot,refs FROM revisions WHERE id=%s FOR SHARE",
                             (rev,)).fetchone()
            if not row:
                return reject(404, "NOT_FOUND")
            check_refs(db, row[1])
            job = "export-" + uuid4().hex
            db.execute("INSERT INTO exports(id,revision,plan,request_key,request,snapshot,refs) "
                       "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                       (job,rev,uuid4().hex,key,Jsonb(body),Jsonb(row[0]),Jsonb(row[1])))
    return dict(jobId=job, state="queued", seq=1)


def export_status(request, project, job):
    if project != PROJECT:
        return reject(404, "NOT_FOUND")
    with connect() as db:
        return export_snapshot(db, job)


def export_snapshot(db, job):
    row = db.execute("SELECT revision,seq,state,stage,code,digest FROM exports WHERE id=%s",
                     (job,)).fetchone()
    if not row:
        return reject(404, "NOT_FOUND")
    rev, seq, state, stage, code, checksum = row
    result = dict(jobId=job, baseRevision=rev, revision=rev, seq=seq, state=state, stage=stage)
    if checksum:
        result.update(artifactId=job, sha256=checksum)
    if code:
        result["error"] = dict(code=code, message=code, retryable=False, requestId=job)
    return result


@app.post(P + "/jobs/{job}/cancel")
def cancel_export(job: str):
    with connect() as db:
        # The first committed terminal state wins. Never revoke a finished artifact.
        db.execute("""
            UPDATE exports SET state='cancelled',seq=seq+1,deadline=NULL
            WHERE id=%s AND state IN ('queued','running')
        """, (job,))
        return export_snapshot(db, job)


app.state.export_status = export_status


@app.get(P + "/artifacts/{job}")
def read(request: Request, job: str):
    with connect() as db:
        row = db.execute("SELECT result,digest,revision,refs FROM exports "
                         "WHERE id=%s AND state='succeeded'", (job,)).fetchone()
        if not row:
            return reject(404, "NOT_FOUND")
        data, checksum, rev, refs = row
        check_refs(db, refs)
        if digest(data) != checksum:
            raise Refused("INVALID_ARTIFACT")
    headers = {"ETag": '"'+checksum+'"', "X-Revision": rev, "Accept-Ranges": "bytes"}
    value = request.headers.get("Range")
    if not value:
        return Response(data, media_type="video/mp4", headers=headers)
    match = re.fullmatch(r"bytes=(\d{1,16})-(\d{0,16})", value)
    if match:
        start = int(match[1])
        end = min(int(match[2] or len(data)), len(data)-1)
        if start <= end:
            headers["Content-Range"] = f"bytes {start}-{end}/{len(data)}"
            return Response(data[start:end+1], 206, headers, "video/mp4")
    return Response(status_code=416, headers={"Content-Range": f"bytes */{len(data)}"})


def gate(db, job, epoch, previous=None, audit=None):
    row = db.execute("""
        SELECT e.plan,e.revision,e.snapshot,e.refs FROM exports e
        JOIN revisions r ON r.id=e.revision AND r.snapshot=e.snapshot AND r.refs=e.refs
        WHERE e.id=%s AND e.epoch=%s AND e.state='running' AND e.deadline>clock_timestamp()
        FOR UPDATE OF e,r
    """, (job,epoch)).fetchone()
    if not row or (previous and previous != row):
        raise Refused("STALE_RESULT")
    data = check_refs(db, row[3], audit)
    # References can block after the initial lease predicate was evaluated.
    if not db.execute("SELECT 1 FROM exports WHERE id=%s AND deadline>clock_timestamp()",
                      (job,)).fetchone():
        raise Refused("STALE_RESULT")
    return row, data


# Reviewed as one set at media-engine ee9d10c. Protocol 1 alone also permits
# synthetic-1, which silently ignores source intervals.
INTERVAL_FILES = {
    "worker.py": "70937dfa881a9d87627cdc5cb467fe36ea4fd58e2829bb89e65889de4492c35d",
    "run.py": "a54b1b4dcfe693d1021e24d616ce3f8dc2deb58874799e5c8bb602fe3d9a700d",
    "streaming.py": "acce22d61d63600e194dfdca5a30238176af516917397e6895cf3e34c6f71694",
    "timeline.py": "8bc749d9a33c80ccbf8d692c3726d4a49d921000076dd796f647efbf9746521b",
}


@contextmanager
def select_worker(command, needs_intervals):
    if not needs_intervals:
        yield command
        return
    if (len(command) != 3 or command[1] != "-B" or Path(command[2]).name != "worker.py"
            or not Path(command[0]).is_absolute() or not Path(command[0]).is_file()):
        raise Refused("UNSUPPORTED_ENGINE")
    root = Path(command[2]).parent
    with TemporaryDirectory() as folder:
        # Execute exactly the checked bytes, even if the adjacent checkout changes.
        for name, expected in INTERVAL_FILES.items():
            try:
                content = (root / name).read_bytes().replace(b"\r\n", b"\n")
            except OSError as exc:
                raise Refused("UNSUPPORTED_ENGINE") from exc
            if digest(content) != expected:
                raise Refused("UNSUPPORTED_ENGINE")
            (Path(folder) / name).write_bytes(content)
        yield [command[0], "-B", str(Path(folder) / "worker.py")]


def claim_export():
    with connect() as db:
        candidate = db.execute("""
            SELECT id,epoch FROM exports WHERE state='queued'
                OR (state='running' AND deadline<=clock_timestamp())
            ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED
        """).fetchone()
        if not candidate:
            return None
        job, epoch = candidate
        # In this experiment an epoch advances exactly once per execution.
        if epoch >= 3:
            db.execute("UPDATE exports SET state='failed',code='RECOVERY_EXHAUSTED',"
                       "seq=seq+1,deadline=NULL WHERE id=%s", (job,))
            return None
        return db.execute("""
            UPDATE exports SET state='running',stage='render',epoch=epoch+1,seq=seq+1,
                deadline=clock_timestamp()+interval '90 seconds'
            WHERE id=%s RETURNING id,epoch
        """, (job,)).fetchone()


def run_export(command, evidence_dir=None):
    ticket = claim_export()
    if not ticket:
        return
    job, epoch = ticket
    try:
        with connect() as db:
            saved, data = gate(db, job, epoch)
        plan, rev, project, refs = saved
        entries, duration, ordered = [], 0, []
        for i, clip in enumerate(project["clips"]):
            source = clip["assetId"]
            ref = refs[source]
            begin, end = clip["inUs"], clip["outUs"]
            if not 0 <= begin < end <= ref["durationUs"] or clip["startUs"] != duration:
                raise Refused("INVALID_INTERVAL")
            item = dict(assetId=ref["assetId"], ref=f"in{i}.mov", digestRef=ref["digestRef"],
                        inUs=begin, outUs=end)
            entries.append((item, data[source]))
            ordered.append(ref)
            duration += end-begin

        def recheck():
            with connect() as db:
                gate(db, job, epoch, saved)
                if not db.execute(
                    "UPDATE exports SET seq=seq+1,stage='verify' WHERE id=%s "
                    "AND state='running' AND epoch=%s AND deadline>clock_timestamp()",
                    (job, epoch)
                ).rowcount:
                    raise Refused("STALE_RESULT")

        needs_intervals = rev == "r2" or any(
            item["inUs"] != 0 or item["outUs"] != ref["durationUs"]
            for (item, _), ref in zip(entries, ordered))
        with select_worker(command, needs_intervals) as selected:
            output, checksum, rendered, report = render_verified(
                job, selected, epoch, rev, plan, entries, duration, recheck, cap=10000000)
        if needs_intervals and rendered.get("engineVersion") != "synthetic-2":
            raise Refused("UNSUPPORTED_ENGINE")
        with connect() as db:
            current = []
            gate(db, job, epoch, saved, current)
            evidence = dict(jobId=job, epoch=epoch, revision=rev, planId=plan, bindings=ordered,
                            renderResult=rendered, verifyResult=report, sha256=checksum,
                            current=current)
            saved_count = db.execute("UPDATE exports SET state='succeeded',result=%s,digest=%s,evidence=%s,"
                       "seq=seq+1,deadline=NULL WHERE id=%s AND epoch=%s AND state='running' "
                       "AND deadline>clock_timestamp()", (output,checksum,Jsonb(evidence),job,epoch)).rowcount
    except (Refused, ValueError, OSError, subprocess.TimeoutExpired) as exc:
        code = str(exc) if isinstance(exc, Refused) else "CHILD_IO"
        with connect() as db:
            # UPDATE can evaluate its deadline before waiting on a row lock.
            # Lock first so a failure cannot end a job after its lease expires.
            if not db.execute("SELECT id FROM exports WHERE id=%s AND epoch=%s "
                              "AND state='running' FOR UPDATE", (job,epoch)).fetchone():
                return
            db.execute("UPDATE exports SET state=%s,code=%s,seq=seq+1,deadline=NULL "
                       "WHERE id=%s AND epoch=%s AND state='running' AND deadline>clock_timestamp()",
                       ("cancelled" if code == "CANCELLED" else "failed",code,job,epoch))
        return

    # The transaction already committed the artifact and its authoritative receipt.
    # Publish the optional local copy only once it has been closed successfully.
    if saved_count and evidence_dir:
        try:
            target = evidence_dir / (job+".json")
            with TemporaryDirectory(dir=evidence_dir) as staging:
                partial = Path(staging) / target.name
                content = json.dumps(evidence)
                if partial.write_text(content, encoding="utf8") != len(content):
                    raise OSError("Incomplete receipt copy")
                partial.replace(target)
        except OSError as exc:
            logging.getLogger(__name__).warning(
                "RECEIPT_COPY_FAILED jobId=%s epoch=%s state=succeeded errno=%s",
                job, epoch, exc.errno)
