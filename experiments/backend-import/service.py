"""M1 experiment. Uploads and session tokens are seeded by the test harness."""
import hashlib
import json
import os
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
import psycopg
from psycopg.rows import dict_row
from starlette.concurrency import run_in_threadpool

app = FastAPI()
P = "/api/v1/projects/{project}"
U = P + "/uploads/{upload}"
J = P + "/jobs/{job}"


def block_size(project):
    return 65536 if project == "synthetic-E01" else 1024


def connect():
    return psycopg.connect(os.environ["FP_EXPERIMENT_DB"])


def digest(data):
    return hashlib.sha256(data).hexdigest()


def reject(status, code, **details):
    return JSONResponse({"code": code, "message": code, "retryable": False,
                         "requestId": uuid4().hex, **details}, status_code=status)


def authorized(request, db, project, upload=None, job=None, write=False):
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    user = db.execute("SELECT owner FROM sessions WHERE token_hash=%s",
                      (digest(token.encode()),)).fetchone()
    if scheme.lower() != "bearer" or not user:
        return reject(401, "LOGIN_REQUIRED")
    if job is not None:
        row = db.execute("SELECT upload FROM jobs WHERE id=%s", (job,)).fetchone()
        upload = row[0] if row else None
    sql = ("SELECT id,size,digest,state,current_job FROM uploads "
           "WHERE owner=%s AND project=%s AND id=%s")
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql + (" FOR UPDATE" if write else ""),
                           (user[0], project, upload)).fetchone() or reject(404, "NOT_FOUND")


def parts(db, upload):
    return [{"n": n, "sha256": h, "bytes": size} for n, h, size in db.execute(
        "SELECT n,digest,length(data) FROM parts WHERE upload=%s ORDER BY n", (upload,))]


@app.get(U)
def snapshot(request: Request, project: str, upload: str):
    with connect() as db:
        u = authorized(request, db, project, upload)
        if isinstance(u, JSONResponse):
            return u
        result = dict(uploadId=upload, state=u["state"], partSize=block_size(project),
                      parts=parts(db, upload), jobId=u["current_job"])
        if u["state"] == "ready":
            result["assetId"] = db.execute("SELECT id FROM assets WHERE upload=%s",
                                           (upload,)).fetchone()[0]
        return result


@app.put(U + "/parts/{n}")
async def put(request: Request, project: str, upload: str, n: int):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > block_size(project):
            return reject(413, "PART_TOO_LARGE")
        data.extend(chunk)
    return await run_in_threadpool(store_part, request, project, upload, n, data)


def store_part(request, project, upload, n, data):
    with connect() as db:
        u = authorized(request, db, project, upload, write=True)
        if isinstance(u, JSONResponse):
            return u
        h = digest(data)
        if (n < 1 or not data or len(data) != min(block_size(project), u["size"] - (n-1)*block_size(project))
                or h != request.headers.get("X-Part-SHA256")):
            return reject(422, "INVALID_PART")
        old = db.execute("SELECT digest FROM parts WHERE upload=%s AND n=%s",
                         (upload, n)).fetchone()
        if old and old[0] != h:
            return reject(409, "PART_CONFLICT")
        if not old:
            if u["state"] != "open":
                return reject(409, "FROZEN")
            db.execute("INSERT INTO parts VALUES (%s,%s,%s,%s)", (upload, n, h, bytes(data)))
        return {"n": n, "sha256": h, "bytes": len(data)}


@app.post(U + "/complete", status_code=202)
def complete(request: Request, project: str, upload: str, body: dict):
    key = request.headers.get("Idempotency-Key")
    if not key:
        return reject(422, "KEY_REQUIRED")
    fingerprint = digest(json.dumps(body, sort_keys=True).encode())
    with connect() as db:
        u = authorized(request, db, project, upload, write=True)
        if isinstance(u, JSONResponse):
            return u
        first = db.execute("SELECT id,body_hash FROM jobs WHERE upload=%s AND parent IS NULL",
                           (upload,)).fetchone()
        if first:
            if first[1] != fingerprint:
                return reject(409, "MANIFEST_CONFLICT")
            job = first[0]
        else:
            received = parts(db, upload)
            missing = set(range(1, (u["size"]-1)//block_size(project)+2)) - {p["n"] for p in received}
            if missing:
                return reject(409, "MISSING_PARTS", missingParts=sorted(missing))
            expected = [{"n": p["n"], "sha256": p["sha256"]} for p in received]
            if body != {"sha256": u["digest"], "parts": expected}:
                return reject(422, "INVALID_MANIFEST")
            job = uuid4().hex
            db.execute("INSERT INTO jobs(id,upload,request_key,body_hash,stage,upload_state) "
                       "VALUES (%s,%s,%s,%s,'assemble','uploaded')", (job, upload, key, fingerprint))
            db.execute("UPDATE uploads SET state='uploaded',current_job=%s WHERE id=%s",
                       (job, upload))
        return {"jobId": job, "uploadId": upload, "state": "uploaded"}


@app.get(J)
def status(request: Request, project: str, job: str):
    if job.startswith("export-") and hasattr(request.app.state, "export_status"):
        return request.app.state.export_status(request, project, job)
    with connect() as db:
        u = authorized(request, db, project, job=job)
        if isinstance(u, JSONResponse):
            return u
        state, stage, seq, phase, error, asset = db.execute(
            "SELECT state,stage,seq,upload_state,error,asset FROM jobs WHERE id=%s",
            (job,)).fetchone()
        result = dict(jobId=job, uploadId=u["id"], state=state, stage=stage,
                      seq=seq, uploadState=phase)
        if error:
            result["error"] = error
        if asset:
            result["assetId"] = asset
        return result


@app.post(J + "/retry", status_code=202)
def retry(request: Request, project: str, job: str):
    key = request.headers.get("Idempotency-Key")
    if not key:
        return reject(422, "KEY_REQUIRED")
    with connect() as db:
        u = authorized(request, db, project, job=job, write=True)
        if isinstance(u, JSONResponse):
            return u
        child = db.execute("SELECT id FROM jobs WHERE parent=%s", (job,)).fetchone()
        if child:
            return {"jobId": child[0]}
        if u["current_job"] != job or not db.execute(
                "SELECT 1 FROM jobs WHERE id=%s AND state='failed' "
                "AND error->>'code'='PROBE_UNAVAILABLE'", (job,)).fetchone():
            return reject(409, "NOT_RETRYABLE")
        new = uuid4().hex
        db.execute("INSERT INTO jobs(id,upload,parent,request_key,body_hash,stage,upload_state) "
                   "VALUES (%s,%s,%s,%s,'','probe','probing')", (new, u["id"], job, key))
        db.execute("UPDATE uploads SET state='probing',current_job=%s WHERE id=%s",
                   (new, u["id"]))
        return {"jobId": new}


@app.get(P + "/assets/{asset}/verification")
def verification(request: Request, project: str, asset: str):
    with connect() as db:
        row = db.execute("SELECT upload,verification,error,error IS NOT NULL FROM assets WHERE id=%s",
                         (asset,)).fetchone()
        u = authorized(request, db, project, upload=row[0] if row else None)
        if isinstance(u, JSONResponse):
            return u
        return verification_receipt(asset, *row[1:])


def verification_receipt(asset, state, error, has_error):
    result = dict(assetId=asset, stage="verify", state=state,
                  usable=state == "succeeded" and not has_error)
    if has_error:
        result["error"] = error
    return result
