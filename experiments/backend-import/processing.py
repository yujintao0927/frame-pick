"""Trusted single-source M1 caller. No public endpoint or user-supplied command."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from psycopg.rows import dict_row

from service import connect, digest, verification_receipt

CAP = 1_000_000


class Refused(Exception):
    pass


def verified(asset, receipt):
    return (isinstance(receipt, dict) and receipt.get("assetId") == asset
            and receipt.get("stage") == "verify" and receipt.get("state") == "succeeded"
            and receipt.get("usable") is True and "error" not in receipt)


def claim(job):
    with connect() as db:
        return db.execute("""
            UPDATE processing SET epoch=epoch+1, state='running',
                deadline=clock_timestamp()+interval '90 seconds'
            WHERE id=%s AND (state='queued' OR
                (state='running' AND deadline<=clock_timestamp()))
            RETURNING epoch
        """, (job,)).fetchone()


def gate(db, job, epoch, previous=None):
    # Lock the same authorization and source rows until registration commits.
    with db.cursor(row_factory=dict_row) as cur:
        row = cur.execute("""
            SELECT p.asset,p.revision,p.duration_us,g.version,a.epoch AS verification_epoch,
                   a.verification,a.error,a.error IS NOT NULL AS has_error,
                   u.original,u.digest
            FROM processing p JOIN assets a ON a.id=p.asset
            JOIN uploads u ON u.id=a.upload AND u.owner=p.owner AND u.project=p.project
            JOIN permission g ON g.owner=p.owner AND g.project=p.project AND g.asset=a.id
            WHERE p.id=%s AND p.epoch=%s AND p.state='running'
              AND p.deadline>clock_timestamp() AND u.state='ready'
              AND g.can_read AND g.can_render
            FOR UPDATE OF p,a,u,g
        """, (job, epoch)).fetchone()
    if not row or not verified(row["asset"], verification_receipt(
            row["asset"], row["verification"], row["error"], row["has_error"])):
        raise Refused("NOT_AUTHORIZED_OR_UNVERIFIED")
    if previous is not None and row != previous:
        raise Refused("INPUT_CHANGED")
    if not row["original"] or digest(row["original"]) != row["digest"]:
        raise Refused("DIGEST_MISMATCH")
    return row


def invoke(command, request, inputs, attempt):
    attempt.mkdir()
    env = {k: os.environ[k] for k in ("SystemRoot", "PATH", "TEMP", "TMP") if k in os.environ}
    proc = subprocess.run([*command, "--inputs", inputs, "--attempt", attempt],
                          input=json.dumps(request).encode()+b"\n", cwd=attempt,
                          capture_output=True, timeout=35, env=env)
    terminal = None
    for line in proc.stdout.splitlines():
        event = json.loads(line)
        if (terminal is not None or not isinstance(event, dict)
                or type(event.get("epoch")) is not int
                or any(event.get(k) != request[k] for k in ("jobId", "epoch", "stage"))):
            raise Refused("INVALID_EVENT")
        if event.get("type") != "progress":
            terminal = event
    if not terminal or terminal.get("assetIds") != [i["assetId"] for i in request["inputs"]]:
        raise Refused("MISSING_OR_WRONG_RESULT")
    if proc.returncode and terminal.get("type") == "cancelled":
        raise Refused("CANCELLED")
    if proc.returncode or terminal.get("type") != "result":
        raise Refused("MEDIA_FAILED")
    return terminal


def render_verified(job, command, epoch, revision, plan, entries, duration, before_verify, cap=CAP):
    base = dict(protocol=1, jobId=job, attempt=epoch, epoch=epoch,
                revision=revision, planId=plan, profileRef="synthetic-180p25",
                limits=dict(timeoutSec=30, outputBytes=cap))
    with TemporaryDirectory() as root:
        inputs = Path(root) / "inputs"
        inputs.mkdir()
        for item, data in entries:
            (inputs / item["ref"]).write_bytes(data)
        render = Path(root) / "render"
        req = dict(base, stage="render", inputs=[item for item, _ in entries])
        result = invoke(command, req, inputs, render)
        output = render / "video.mp4"
        if (result.get("outputRef") != output.name or output.is_symlink()
                or not output.is_file() or not 0 < output.stat().st_size <= cap
                or result.get("durationUs") != duration):
            raise Refused("INVALID_OUTPUT")
        data = output.read_bytes()
        checksum = digest(data)
        if checksum != result.get("digestRef"):
            raise Refused("DIGEST_MISMATCH")
        before_verify()
        req = dict(base, stage="verify", durationUs=duration, inputs=[dict(
            assetId="rendered", ref=output.name, digestRef=checksum)])
        report = invoke(command, req, render, Path(root) / "verify")
        if (report.get("digestRef") != checksum or report.get("durationUs") != duration
                or report.get("frames") != (duration*25+999999)//1000000
                or report.get("samples") != (duration*48000+999999)//1000000):
            raise Refused("INVALID_VERIFICATION")
    return data, checksum, result, report


def run(job, command):
    claimed = claim(job)
    if not claimed:
        return
    epoch, = claimed
    try:
        with connect() as db:
            source = gate(db, job, epoch)
        def recheck():
            with connect() as db:
                gate(db, job, epoch, source)

        entry = dict(assetId=source["asset"], ref="inA.mov", digestRef=source["digest"])
        data, checksum, _, _ = render_verified(
            job, command, epoch, source["revision"], "plan1",
            [(entry, source["original"])], source["duration_us"], recheck)
        with connect() as db:
            gate(db, job, epoch, source)
            db.execute("UPDATE processing SET state='succeeded',result=%s,digest=%s,deadline=NULL "
                       "WHERE id=%s AND state='running' AND epoch=%s AND deadline>clock_timestamp()",
                       (data, checksum, job, epoch))
    except (Refused, ValueError, OSError, subprocess.TimeoutExpired) as exc:
        code = str(exc) if isinstance(exc, Refused) else "CHILD_IO"
        with connect() as db:
            db.execute("UPDATE processing SET state=%s,code=%s,deadline=NULL "
                       "WHERE id=%s AND state='running' AND epoch=%s AND deadline>clock_timestamp()",
                       ("cancelled" if code == "CANCELLED" else "failed", code, job, epoch))
