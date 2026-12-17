"""Run one durable claim per process. Only the experiment runner injects faults."""
import argparse
import os
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import imageio_ffmpeg
from psycopg.types.json import Jsonb

from service import connect, digest


def claim():
    with connect() as db:
        return db.execute("""
            WITH next AS (
                SELECT id FROM jobs WHERE state='queued'
                  OR (state='running' AND deadline<=clock_timestamp())
                ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            UPDATE jobs SET state='running',epoch=epoch+1,seq=seq+1,
                deadline=clock_timestamp()+interval '45 seconds'
            FROM next WHERE jobs.id=next.id RETURNING jobs.id,upload,epoch
        """).fetchone()


def guard(db, ticket):
    job, upload, epoch = ticket
    return db.execute("""
        SELECT 1 FROM uploads u JOIN jobs j ON j.id=u.current_job
        WHERE j.id=%s AND u.id=%s AND j.epoch=%s AND j.state='running'
          AND j.deadline>clock_timestamp() FOR UPDATE OF u,j
    """, (job, upload, epoch)).fetchone()


def assemble(ticket):
    job, upload, _ = ticket
    with connect() as db:
        if not guard(db, ticket):
            return None
        original, expected = db.execute("SELECT original,digest FROM uploads WHERE id=%s",
                                        (upload,)).fetchone()
        if original is None:
            original = b"".join(row[0] for row in db.execute(
                "SELECT data FROM parts WHERE upload=%s ORDER BY n", (upload,)))
        if digest(original) != expected:
            return b""
        db.execute("UPDATE uploads SET original=%s,state='probing' WHERE id=%s",
                   (original, upload))
        db.execute("UPDATE jobs SET stage='probe',upload_state='probing',seq=seq+1 WHERE id=%s",
                   (job,))
        return original


def finish(ticket, code=None):
    job, upload, _ = ticket
    with connect() as db:
        if not guard(db, ticket):
            return False
        asset = error = None
        if code:
            phase = "integrity_failed" if code == "INTEGRITY" else "probe_failed"
            message = {"INVALID_MEDIA": "无法解码，请替换文件。",
                       "INTEGRITY": "文件摘要不符。",
                       "PROBE_UNAVAILABLE": "Probe unavailable"}[code]
            error = Jsonb(dict(code=code, message=message, retryable=code == "PROBE_UNAVAILABLE",
                               requestId=uuid4().hex))
        else:
            phase = "ready"
            asset = uuid4().hex
            db.execute("INSERT INTO assets(id,upload) VALUES (%s,%s)", (asset, upload))
        db.execute("UPDATE uploads SET state=%s WHERE id=%s", (phase, upload))
        db.execute("UPDATE jobs SET state=%s,upload_state=%s,seq=seq+1,deadline=NULL,"
                   "error=%s,asset=%s WHERE id=%s",
                   ("failed" if code else "succeeded", phase, error, asset, job))
        return True


def probe(data, unavailable, full=False):
    with TemporaryDirectory() as root:
        path = Path(root) / "source"
        path.write_bytes(data)
        return decode(path, data, unavailable, full)


def decode(path, data, unavailable, full):
    fmt = "mov" if data[4:8] == b"ftyp" else "matroska"
    options = ["-map", "0:a?"] if full else ["-frames:v", "1"]
    env = {k: os.environ[k] for k in ("SystemRoot", "TEMP", "TMP") if k in os.environ}
    for attempt in range(3):
        try:
            if unavailable:
                raise OSError("simulated unavailable decoder")
            result = subprocess.run([
                imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-xerror",
                "-protocol_whitelist", "file", "-f", fmt, "-i", str(path),
                "-map", "0:v:0", *options, "-abort_on", "empty_output", "-f", "null", "-"
            ], stdin=subprocess.DEVNULL, capture_output=True, timeout=8, env=env)
            if result.returncode:
                return "DECODE_FAILED" if full else "INVALID_MEDIA"
            return None
        except (OSError, subprocess.TimeoutExpired):
            if attempt == 2:
                return "PROBE_UNAVAILABLE"
            time.sleep(.1 * 2**attempt)


def verify_next():
    with connect() as db:
        row = db.execute("""
            WITH next AS (
                SELECT id FROM assets WHERE verification='pending'
                  OR (verification='running' AND deadline<=clock_timestamp())
                ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED
            )
            UPDATE assets SET verification='running',epoch=epoch+1,
                deadline=clock_timestamp()+interval '45 seconds'
            FROM next WHERE assets.id=next.id RETURNING assets.id,upload,epoch
        """).fetchone()
        if not row:
            return
        asset, upload, epoch = row
        data = db.execute("SELECT original FROM uploads WHERE id=%s", (upload,)).fetchone()[0]
    code = probe(data, False, full=True)
    error = None
    if code:
        temporary = code == "PROBE_UNAVAILABLE"
        error = Jsonb(dict(code=code, requestId=uuid4().hex, retryable=temporary,
                           message="解码器暂不可用。" if temporary else "完整解码失败，请替换原件。"))
    with connect() as db:
        db.execute("UPDATE assets SET verification=%s,error=%s,deadline=NULL "
                   "WHERE id=%s AND epoch=%s AND verification='running' "
                   "AND deadline>clock_timestamp()",
                   ("failed" if code else "succeeded", error, asset, epoch))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--unavailable", action="store_true")
    parser.add_argument("--verify-next", action="store_true")
    args = parser.parse_args()
    if args.verify_next:
        verify_next()
        raise SystemExit
    ticket = claim()
    if ticket:
        data = assemble(ticket)
        if data is not None:
            finish(ticket, probe(data, args.unavailable) if data else "INTEGRITY")
