"""Loopback-only synthetic E01 integration. Never accepts an external DSN."""
import argparse
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
from threading import Event, Thread
import time
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse
import uvicorn

from service import app, block_size, connect, digest, reject, snapshot
from temporary import database, HERE

from projects import P, PROJECT, run_export


@app.get("/health")
def health():
    return {"ready": app.state.worker.poll() is None}


@app.post("/__stop")
def stop():
    app.state.server.should_exit = True
    return {"stopping": True}


@app.post(P + "/uploads")
def create_upload(request: Request, body: dict):
    source = body.get("sourceId")
    entry = app.state.manifest.get(source) if isinstance(source, str) else None
    if not entry or body.get("sha256") != entry["digestRef"] or body.get("bytes") != entry["size"]:
        return reject(422, "UNKNOWN_SYNTHETIC_SOURCE")
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(1)")
        existing = db.execute("SELECT upload FROM sources WHERE source=%s", (source,)).fetchone()
        if existing:
            return snapshot(request, PROJECT, existing[0])
        upload = uuid4().hex
        db.execute("INSERT INTO uploads(id,owner,project,size,digest) VALUES (%s,'alice',%s,%s,%s)",
                   (upload, PROJECT, entry["size"], entry["digestRef"]))
        db.execute("INSERT INTO sources(source,upload,expected,duration) VALUES (%s,%s,%s,%s)",
                   (source, upload, entry["digestRef"], entry["durationUs"]))
    return JSONResponse(dict(uploadId=upload, state="open", partSize=block_size(PROJECT),
                             parts=[]), status_code=201)


@app.get(P + "/uploads")
def uploads():
    with connect() as db:
        rows = db.execute("""
            SELECT s.source,u.id,u.state,u.current_job,a.id,u.digest
            FROM sources s JOIN uploads u ON s.upload=u.id LEFT JOIN assets a ON a.upload=u.id
            ORDER BY s.source
        """)
        return {"items": [dict(sourceId=s, uploadId=u, state=state, jobId=j, sha256=h,
                               **({"assetId": a} if a else {})) for s,u,state,j,a,h in rows]}


def dispatch():
    import worker
    while True:
        ticket = worker.claim()
        if ticket:
            data = worker.assemble(ticket)
            if data is not None:
                worker.finish(ticket, worker.probe(data, False) if data else "INTEGRITY")
        worker.verify_next()
        run_export([os.environ["FP_MEDIA_PYTHON"], "-B", os.environ["FP_MEDIA_WORKER"]],
                   Path(os.environ["FP_RECEIPTS"]))
        if not ticket:
            time.sleep(.2)


@contextmanager
def supervised_dispatch():
    """Keep one dispatcher attached to this API's disposable database."""
    command = [sys.executable, "-B", __file__, "--dispatch"]
    stopped = Event()
    app.state.worker = subprocess.Popen(command)

    def supervise():
        delay = .25
        started = time.monotonic()
        while not stopped.wait(.25):
            if app.state.worker.poll() is None:
                continue
            if time.monotonic() - started > 10:
                delay = .25
            print(f"Dispatcher exited; restarting in {delay}s", file=sys.stderr, flush=True)
            if stopped.wait(delay):
                return
            delay = min(delay * 2, 5)
            started = time.monotonic()
            try:
                app.state.worker = subprocess.Popen(command)
            except OSError as exc:
                print(f"Dispatcher launch failed: errno={exc.errno}", file=sys.stderr, flush=True)

    monitor = Thread(target=supervise, name="dispatch-monitor")
    monitor.start()
    try:
        yield
    finally:
        stopped.set()
        monitor.join()
        proc = app.state.worker
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=10)


def setup_sources(runtime, media):
    dest = runtime / "sources"
    subprocess.run([os.environ["FP_MEDIA_PYTHON"], "-B", media / "e01/generate.py", dest],
                   check=True, timeout=120)
    manifest = json.loads((dest / "manifest.json").read_text(encoding="utf8"))["sources"]
    for entry in manifest.values():
        data = (dest / entry["ref"]).read_bytes()
        if digest(data) != entry["digestRef"]:
            raise ValueError("Source digest mismatch")
        entry["size"] = len(data)
    return manifest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18761)
    parser.add_argument("--runtime", type=Path, required=True)
    args = parser.parse_args()
    runtime = args.runtime.resolve()
    runtime.mkdir(exist_ok=False)
    media = Path(os.environ["FP_MEDIA_WORKER"]).resolve(strict=True).parent
    token = secrets.token_hex(32)
    with ExitStack() as stack:
        stack.callback(shutil.rmtree, runtime)
        app.state.manifest = setup_sources(runtime, media)
        os.environ["FP_EXPERIMENT_DB"] = stack.enter_context(database(runtime))
        with connect() as db:
            db.execute("INSERT INTO sessions VALUES (%s,'alice')", (digest(token.encode()),))
            db.execute((HERE / "e01.sql").read_text(encoding="utf8"))
        (runtime / "token").write_text(token, encoding="ascii")

        @app.middleware("http")
        async def guard(request: Request, call_next):
            if request.url.path != "/health" and not secrets.compare_digest(
                    request.headers.get("authorization", "").encode(), ("Bearer "+token).encode()):
                return reject(401, "LOGIN_REQUIRED")
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            return response

        (runtime / "receipts").mkdir()
        os.environ["FP_RECEIPTS"] = str(runtime / "receipts")
        stack.enter_context(supervised_dispatch())
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port,
                                               access_log=False, log_level="warning"))
        app.state.server = server
        print(f"Loopback http://127.0.0.1:{args.port}  runtime={runtime}", flush=True)
        server.run()


if __name__ == "__main__":
    if sys.argv[1:] == ["--dispatch"]:
        dispatch()
    else:
        main()
