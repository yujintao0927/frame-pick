from pathlib import Path
import os
import subprocess
import sys

import imageio_ffmpeg
import pytest

import processing
import service
from test_import import HERE, client, database, sha, submit, run_worker

FAKE = [sys.executable, "-B", str(HERE / "fake_media.py")]


def prepare(data=b"stand-in", duration=1000000):
    with service.connect() as db:
        db.execute("INSERT INTO uploads VALUES ('u','alice','demo',%s,%s,'ready',NULL,%s)",
                   (len(data), sha(data), data))
        db.execute("INSERT INTO assets(id,upload,verification) VALUES ('A','u','succeeded')")
        db.execute("INSERT INTO permission VALUES ('alice','demo','A',true,true,1)")
        db.execute("INSERT INTO processing(id,owner,project,asset,revision,duration_us) "
                   "VALUES ('j','alice','demo','A','r1',%s)", (duration,))


def status():
    with service.connect() as db:
        return db.execute("SELECT state,result,digest FROM processing WHERE id='j'").fetchone()


@pytest.mark.parametrize("fault", ["missing", "wrong", "epoch", "failed", "cancelled",
                                    "digest", "double", "ok"])
def test_jsonl(client, fault):
    prepare()
    processing.run("j", FAKE + ["--fault", fault])
    if fault == "ok":
        assert status() == ("succeeded", b"stand-in", sha(b"stand-in"))
        processing.run("j", FAKE + ["--fault", "failed"])
        assert status()[0] == "succeeded"
    else:
        assert status() == ("cancelled" if fault == "cancelled" else "failed", None, None)


CHANGES = [
    "UPDATE permission SET can_read=false",
    "UPDATE permission SET can_render=false",
    "UPDATE permission SET asset=NULL",
    "UPDATE assets SET verification='failed'",
    "UPDATE assets SET verification='pending'",
    "UPDATE assets SET error='{}'",
]


@pytest.mark.parametrize("change", CHANGES)
def test_before_launch(client, change, monkeypatch):
    prepare()
    with service.connect() as db:
        db.execute(change)
    monkeypatch.setattr(processing, "invoke", lambda *a: pytest.fail("child launched"))
    processing.run("j", FAKE)
    assert status() == ("failed", None, None)


@pytest.mark.parametrize("change", CHANGES + [
    "UPDATE permission SET version=version+1",
    "UPDATE processing SET state='cancelled'",
    "UPDATE processing SET deadline=clock_timestamp()-interval '1 second'",
    "UPDATE processing SET epoch=epoch+1",
])
def test_before_commit(client, monkeypatch, change):
    prepare()
    invoke = processing.invoke
    stages = []

    def interleave(command, request, *args):
        result = invoke(command, request, *args)
        stages.append(request["stage"])
        if request["stage"] == "verify":
            with service.connect() as db:
                db.execute(change)
        return result

    monkeypatch.setattr(processing, "invoke", interleave)
    processing.run("j", FAKE)
    assert stages == ["render", "verify"]
    assert status()[1:] == (None, None)


def test_late_result(client, monkeypatch):
    prepare()
    invoke = processing.invoke
    def interleave(command, request, *args):
        result = invoke(command, request, *args)
        if request["stage"] == "verify" and request["epoch"] == 1:
            with service.connect() as db:
                db.execute("UPDATE processing SET deadline=clock_timestamp()-interval '1 second'")
            processing.run("j", FAKE + ["--fault", "failed"])
        return result
    monkeypatch.setattr(processing, "invoke", interleave)
    processing.run("j", FAKE)
    assert status() == ("failed", None, None)


if os.getenv("FP_MEDIA_WORKER"):
    def test_real_worker(client, tmp_path):
        path = tmp_path / "source.mov"
        subprocess.run([
            imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i",
            "testsrc2=size=320x180:rate=25:duration=2", "-f", "lavfi", "-i",
            "sine=sample_rate=48000:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "pcm_s16le", "-movflags", "+faststart", str(path)
        ], check=True)
        data = path.read_bytes()
        job = submit(client, data)
        run_worker()
        asset = client.get(job).json()["assetId"]
        run_worker("--verify-next")
        with service.connect() as db:
            db.execute("INSERT INTO permission VALUES ('alice','demo',%s,true,true,1)", (asset,))
            db.execute("INSERT INTO processing(id,owner,project,asset,revision,duration_us) "
                       "VALUES ('j','alice','demo',%s,'r1',2000000)", (asset,))
        processing.run("j", [os.getenv("FP_MEDIA_PYTHON", sys.executable), "-B",
                             str(Path(os.environ["FP_MEDIA_WORKER"]).resolve(strict=True))])
        state, output, digest = status()
        assert state == "succeeded" and output != data and sha(output) == digest
