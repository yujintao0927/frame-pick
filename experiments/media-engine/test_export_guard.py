"""T08. Local synthetic replay through the actual backend caller, without a database."""

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from unittest.mock import patch

import numpy as np
import psutil
from e01.render import readback
from run import ENC, FF
from streaming import digest

WORKER = Path(__file__).with_name("worker.py").resolve()
CAP = 10_000_000
COLLISION = b"occupied by this experiment"


def decode(file, seconds):
    """Read every barcode and every 100 ms of audio without worker verification code."""
    frames = readback(file)
    expected = [(k, n) for k in "ajgdhi" for n in range(50)]
    assert frames == expected[-seconds * 25 :]
    pcm = subprocess.check_output(FF + ["-i", file, "-vn", "-f", "f32le", "-"])
    windows = np.frombuffer(pcm, "<f4").reshape(-1, 4800)
    tones = np.abs(np.fft.rfft(windows)).argmax(axis=1) * 10
    hz = [(ord(k) - 96) * 30 + 300 for k in "ajgdhi" for _ in range(20)]
    np.testing.assert_array_equal(tones, hz[-seconds * 10 :])
    return {
        "frames": len(frames),
        "first": frames[0],
        "last": frames[-1],
        "samples": windows.size,
        "pcmSHA256": hashlib.sha256(pcm).hexdigest(),
        "sha256": digest(file),
    }


def stop_owned(parent, command, target, whole, deadline):
    """Only signal the encoder descended from this Popen in its exclusive attempt."""
    threshold = 48 if whole else 65536
    while parent.is_running() and time.monotonic() < deadline:
        if target.is_file() and target.stat().st_size >= threshold:
            for child in parent.children(recursive=True):
                if Path(child.name()).stem.lower() != "ffmpeg":
                    continue
                args = child.cmdline()
                owner = child.parent()
                if not (
                    owner
                    and str(command[2]) in owner.cmdline()
                    and Path(owner.cwd()).samefile(target.parent)
                    and Path(child.cwd()).samefile(target.parent)
                    and args[-1] == "video.mp4"
                    and "-fs" in args
                ):
                    continue
                assert child.is_running() and owner.is_running()
                # On Windows a venv can have a launcher above the actual Python worker.
                if whole:
                    owner.kill()
                child.kill()
                return [child, owner]
        time.sleep(0.001)
    raise AssertionError("No live owned encoder observed after the first write")


def interrupted(command, request, cwd, env, timeout, fault):
    deadline = time.monotonic() + timeout
    with (
        ThreadPoolExecutor(max_workers=1) as executor,
        subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=env,
        ) as p,
    ):
        parent = psutil.Process(p.pid)
        owned = []
        try:
            p.stdin.write(request)
            p.stdin.flush()
            progress = executor.submit(p.stdout.readline).result(
                timeout=deadline - time.monotonic()
            )
            assert json.loads(progress)["type"] == "progress"
            target = cwd / "video.mp4"
            if fault == "occupied":
                # Introduce an exclusive-create conflict only after the empty-dir guard.
                with target.open("xb") as f:
                    f.write(COLLISION)
            else:
                owned = stop_owned(
                    parent, command, target, fault == "interrupted", deadline
                )
            rest, err = p.communicate(timeout=deadline - time.monotonic())
        except BaseException:
            # This Popen's tree only, never processes selected by global name or PID.
            with suppress(psutil.NoSuchProcess):
                owned.extend(parent.children(recursive=True))
            for child in reversed(owned):
                with suppress(psutil.NoSuchProcess):
                    if Path(child.cwd()).samefile(cwd):
                        child.kill()
            p.kill()
            p.wait(timeout=5)
            psutil.wait_procs(owned, timeout=5)
            raise
        if fault == "occupied":
            assert target.read_bytes() == COLLISION
        else:
            _, alive = psutil.wait_procs(owned, timeout=5)
            assert not alive
        return subprocess.CompletedProcess(command, p.returncode, progress + rest, err)


class Observer:
    """Keep the backend event parser intact. Record the real child result before cleanup."""

    def __init__(self, directory, fault):
        self.directory = directory
        self.fault = fault
        self.events = {}
        self.rechecked = False
        self.root = None

    def run(self, command, *, input, cwd, capture_output, timeout, env):
        req = json.loads(input)
        stage = req["stage"]
        assert capture_output and not any(cwd.iterdir()) and cwd.name == stage
        assert (
            command[-2:] == ["--attempt", cwd] and req["attempt"] == req["epoch"] == 1
        )
        expected_input = (
            "quarantine"
            if self.fault == "diagnostic"
            else ("inputs" if stage == "render" else "render")
        )
        assert command[-4] == "--inputs" and command[-3] == cwd.parent / expected_input
        inputs = command[-3]
        hashes = {path.name: digest(path) for path in inputs.iterdir()}
        if self.root is None:
            self.root = cwd.parent
        assert self.root == cwd.parent and stage not in self.events
        assert self.fault == "diagnostic" or not self.directory.is_relative_to(
            self.root
        )
        (self.directory / f"{stage}.request.jsonl").write_bytes(input)
        if self.fault in ("occupied", "encoder", "interrupted") and stage == "render":
            proc = interrupted(command, input, cwd, env, timeout, self.fault)
        else:
            proc = subprocess.run(
                command,
                check=False,
                input=input,
                cwd=cwd,
                capture_output=True,
                timeout=timeout,
                env=env,
            )
        (self.directory / f"{stage}.events.jsonl").write_bytes(proc.stdout)
        assert hashes == {path.name: digest(path) for path in inputs.iterdir()}
        events = [json.loads(row) for row in proc.stdout.splitlines()]
        assert events
        if stage == "render":
            assert events[0]["type"] == "progress"
        assert all(e["type"] == "progress" for e in events[:-1])
        assert all(e[k] == req[k] for k in ("jobId", "epoch", "stage") for e in events)
        assert len(events) in (1, 2)
        terminal = events[-1] if events[-1]["type"] != "progress" else None
        if terminal:
            assert terminal["assetIds"] == [i["assetId"] for i in req["inputs"]]
            if terminal["type"] == "failed":
                assert not {"outputRef", "digestRef"} & terminal.keys()
        target = cwd / "video.mp4"
        assert set(cwd.iterdir()) == ({target} if target.is_file() else set())
        self.events[stage] = {
            "exit": proc.returncode,
            "terminal": terminal,
            "attempt": cwd.name,
            "remainingBytes": target.stat().st_size if target.exists() else None,
        }
        if stage == "render" and self.fault in ("encoder", "interrupted"):
            assert target.stat().st_size >= (65536 if self.fault == "encoder" else 48)
            copy = self.directory / "quarantine"
            copy.mkdir()
            (copy / "video.mp4").write_bytes(target.read_bytes())
            assert digest(copy / "video.mp4") == digest(target)
        return proc


def reject_partial(processing, selected, directory, duration):
    """Separate diagnostic call, never a continuation of a failed backend job."""
    copy = directory / "quarantine"
    item = {
        "assetId": "rendered",
        "ref": "video.mp4",
        "digestRef": digest(copy / "video.mp4"),
    }
    req = json.loads((directory / "render.request.jsonl").read_bytes())
    req.update(
        jobId="diagnostic-" + directory.name,
        stage="verify",
        inputs=[item],
        durationUs=duration,
    )
    observer = Observer(directory, "diagnostic")
    with patch.object(processing, "subprocess", observer):
        try:
            processing.invoke(selected, req, copy, directory / "verify")
        except processing.Refused as exc:
            assert str(exc) == "MEDIA_FAILED"
        else:
            raise AssertionError("Partial artifact verified")
    event = observer.events["verify"]
    assert event["exit"] == 1 and event["terminal"]["code"] == "DECODE_FAILED"
    assert event["terminal"]["type"] == "failed" and not event["terminal"]["retryable"]
    return event


def run(root, backend, out):
    if not __debug__ or not sys.dont_write_bytecode:
        raise ValueError("Run with -B and assertions enabled")
    sys.path.insert(0, str(backend))
    import processing
    from projects import select_worker

    prior = root / "evidence/r1"
    receipt = json.loads((prior / "verify.events.jsonl").read_bytes().splitlines()[-1])
    old = out / "previous-r1.mp4"
    old.write_bytes((prior / "render/video.mp4").read_bytes())
    assert (
        receipt["type"] == "result"
        and receipt["stage"] == "verify"
        and digest(old) == receipt["digestRef"]
    )
    report = {"previous": decode(old, 12), "cases": {}}
    req = json.loads((root / "evidence/r2/render.request.jsonl").read_bytes())
    assert req["revision"] == "r2" and req["protocol"] == 1
    entries = []
    for i, (key, item) in enumerate(zip("ajgdhi", req["inputs"], strict=True)):
        src = root / "sources" / f"{key}.mov"
        assert item["ref"] == src.name and digest(src) == item["digestRef"]
        assert (item["inUs"], item["outUs"]) == (1_000_000 if i == 0 else 0, 2_000_000)
        entries.append((dict(item, ref=f"in{i}.mov"), src.read_bytes()))

    # A larger, independent local fixture forces FFmpeg to flush actual media payload.
    stress = out / "stress.mov"
    subprocess.run(
        FF
        + [
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=25:duration=24",
            "-f",
            "lavfi",
            "-i",
            "sine=r=48000:d=24",
            *ENC,
            "-c:a",
            "pcm_s16le",
            stress,
        ],
        check=True,
        timeout=30,
    )
    long_entry = [
        (
            {
                "assetId": "stress",
                "ref": "in0.mov",
                "digestRef": digest(stress),
                "inUs": 0,
                "outUs": 24_000_000,
            },
            stress.read_bytes(),
        )
    ]

    attempts = set()
    for fault, worker_code, caller_code in (
        ("quota", "OUTPUT_LIMIT", "MEDIA_FAILED"),
        ("occupied", "RENDER_FAILED", "MEDIA_FAILED"),
        ("encoder", "RENDER_FAILED", "MEDIA_FAILED"),
        ("interrupted", None, "MISSING_OR_WRONG_RESULT"),
        ("changed", "DIGEST_MISMATCH", "MEDIA_FAILED"),
        ("retry", None, None),
    ):
        directory = out / fault
        directory.mkdir()
        before = digest(old)
        assert before == report["previous"]["sha256"]
        observer = Observer(directory, fault)

        def recheck(observer=observer, before=before):
            assert digest(old) == before
            observer.rechecked = True
            if observer.fault == "changed":
                # Only mutate this attempt, after the backend hashed its output.
                target = observer.root / "render/video.mp4"
                assert (
                    not target.is_symlink()
                    and target.resolve().parent == observer.root.resolve() / "render"
                )
                assert (
                    digest(target) == observer.events["render"]["terminal"]["digestRef"]
                )
                with target.open("r+b") as dest:
                    dest.truncate(target.stat().st_size // 2)
                observer.events["render"]["truncatedTo"] = target.stat().st_size

        duration = 24_000_000 if fault == "encoder" else 11_000_000
        refused = None
        command = [sys.executable, "-B", str(WORKER)]
        with select_worker(command, True) as selected:
            with patch.object(processing, "subprocess", observer):
                try:
                    data, checksum, rendered, verified = processing.render_verified(
                        "job-" + fault,
                        selected,
                        1,
                        "stress" if fault == "encoder" else "r2",
                        "plan-" + fault,
                        long_entry if fault == "encoder" else entries,
                        duration,
                        recheck,
                        cap=65536 if fault == "quota" else CAP,
                    )
                except processing.Refused as exc:
                    refused = str(exc)
                    assert caller_code and refused == caller_code, (
                        fault,
                        str(exc),
                        observer.events,
                    )
                else:
                    assert caller_code is None, f"Unexpected success: {fault}"
                    assert (
                        rendered["engineVersion"]
                        == verified["engineVersion"]
                        == "synthetic-2"
                    )
                    new = directory / "accepted-r2.mp4"
                    assert 65536 < len(data) <= CAP
                    new.write_bytes(data)
                    report["new"] = decode(new, 11)
                    assert checksum == digest(new) == verified["digestRef"] != before
                    assert (verified["frames"], verified["samples"]) == (275, 528000)

            assert not observer.root.exists() and observer.root not in attempts
            attempts.add(observer.root)
            verify_called = fault in ("retry", "changed")
            assert observer.rechecked == verify_called
            assert list(observer.events) == (
                ["render", "verify"] if verify_called else ["render"]
            )
            render = observer.events["render"]
            if verify_called:
                assert render["exit"] == 0 and render["terminal"]["type"] == "result"
            final = observer.events["verify"] if verify_called else render
            if worker_code:
                assert final["exit"] == 1 and final["terminal"]["code"] == worker_code
                assert (
                    final["terminal"]["type"] == "failed"
                    and final["terminal"]["retryable"] is False
                )
            elif fault == "interrupted":
                assert render["exit"] != 0 and render["terminal"] is None
            else:
                assert all(
                    e["exit"] == 0 and e["terminal"]["type"] == "result"
                    for e in observer.events.values()
                )
            if fault == "quota":
                assert render["remainingBytes"] is None
            if fault == "occupied":
                assert render["remainingBytes"] == len(COLLISION)
            if fault in ("encoder", "interrupted"):
                render["diagnosticVerify"] = reject_partial(
                    processing, selected, directory, duration
                )
        assert not Path(selected[2]).parent.exists()
        assert digest(old) == before
        report["cases"][fault] = {
            "stages": observer.events,
            "attemptRoot": observer.root.name,
            "refused": refused,
            "attemptRemoved": not observer.root.exists(),
            "workerCopyRemoved": not Path(selected[2]).parent.exists(),
            "oldBefore": before,
            "oldAfter": digest(old),
        }
        print(
            fault,
            refused,
            "verify" if verify_called else "render",
            final["exit"],
            render["remainingBytes"],
            before[:12],
            flush=True,
        )
    assert decode(old, 12) == report["previous"]
    assert digest(prior / "render/video.mp4") == digest(old)
    assert list(out.glob("*/accepted-*.mp4")) == [out / "retry/accepted-r2.mp4"]
    (out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "work", type=Path, help="E01 replay root with sources and evidence"
    )
    parser.add_argument(
        "backend", type=Path, help="Trusted backend experiments/backend-import"
    )
    args = parser.parse_args()
    out = Path(tempfile.mkdtemp(prefix="fp-export-guard-"))
    print(out, flush=True)
    run(args.work.resolve(), args.backend.resolve(), out)
