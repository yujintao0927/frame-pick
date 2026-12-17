"""Real E01 media with the backend's disposable PostgreSQL fixture. No server or DSN argument."""

import importlib.util
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import numpy as np
from streaming import digest
from test_playback_seam import BOTH, LEFT, attempt, request
from test_source_context import check, decode


def load_backend():
    # Both worktrees have test_source_context.py and worker.py.
    folder = Path(__file__).resolve().parents[3] / "backend/experiments/backend-import"
    sys.path.insert(0, str(folder))
    spec = importlib.util.spec_from_file_location("backend_context", folder / "test_source_context.py")
    backend = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(backend)
    assert Path(backend.worker.__file__).resolve() == folder / "worker.py"
    return backend


def exercise(backend, root, scratch, stage):
    with backend.isolated_import() as (assets, inputs, change):
        with backend.connect() as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            project, refs = db.execute("SELECT snapshot,refs FROM revisions WHERE id='r2'").fetchone()
        assert project == inputs["e01"]["editedProject"]
        assert project["projectId"] == "synthetic-E01" and project["revision"] == "r2"
        saved = {r["assetId"]: r for r in refs.values()}
        hashes = {s: r["digestRef"] for s, r in refs.items()}
        assert all(r["sourceId"] == s and r["assetId"] == assets[s] for s, r in refs.items())
        parts = request(project, assets, saved, BOTH)
        assert [(p.source, p.instance, p.span) for p in parts] == [
            ("a", "a", (1800000, 2000000)), ("j", "j", (0, 200000))]

        def fresh(pieces):
            assert pieces == parts
            try:
                coords = backend.fresh_span(assets, *BOTH)
            except backend.Refused as exc:
                raise ValueError(str(exc)) from exc
            if coords != [p.project for p in parts]:
                raise ValueError("POSITION")

        # The local source files are authorized synthetic fixtures, never supplied by locate().
        fresh(parts)
        originals = {}
        for key in "aj":
            path = root / "sources" / (key + ".mov")
            assert digest(path) == hashes[key]
            originals[key] = decode(path, [(key, n) for n in range(50)])
        expected = np.r_[originals["a"][86400:], originals["j"][:9600]]
        codes = np.r_[109:114, 640:645]
        cache = {}

        def run(hook, deliver, reads):
            attempt(root, scratch, {"hashes": hashes}, parts, cache, hook, deliver, reads, fresh=fresh)

        if stage == "cache-hit":
            success, reads = Mock(), []
            run(lambda event: None, success, reads)
            success.assert_called_once()
            assert reads == ["a", "j"] and parts in cache
            np.testing.assert_array_equal(success.call_args.args[0], expected)
            np.testing.assert_array_equal(success.call_args.args[1], codes)

        committed = []

        def revoke(event):
            if event != stage:
                return
            if event == "decoded":
                pending, = scratch.rglob("pending.npz")
                with np.load(pending, allow_pickle=False) as output:
                    np.testing.assert_array_equal(output["pcm"], expected)
                    np.testing.assert_array_equal(output["codes"], codes)
            else:
                assert parts in cache
            change("revoke-j")
            committed.append(event)

        deliver, reads = Mock(), []
        with check.assertRaisesRegex(ValueError, "^ACCESS$"):
            run(revoke, deliver, reads)
        assert committed == [stage] and reads == (["a", "j"] if stage == "decoded" else [])
        assert not cache and not list(scratch.iterdir())
        deliver.assert_not_called()
        print(stage, "19200 samples / 10 frames verified; revoke-j committed; reads", reads,
              "delivered=0 cache=0 files=0", flush=True)

        # Re-enabling read does not update the saved references of historical r2.
        change("renew-j")
        assert backend.fresh_span(assets, *LEFT) == [LEFT]
        retry = []
        with check.assertRaisesRegex(ValueError, "^SOURCE_CHANGED$"):
            run(lambda event: None, deliver, retry)
        assert not retry and not cache and not list(scratch.iterdir())
        deliver.assert_not_called()
        print(stage, "renew-j: SOURCE_CHANGED; left-only still valid", flush=True)


if __name__ == "__main__":
    if not __debug__ or not sys.dont_write_bytecode:
        raise ValueError("Run with -B and assertions enabled")
    sources = Path(os.environ["FP_E01_SOURCES"]).resolve()
    assert sources.name == "sources"
    api = load_backend()
    for phase in ("decoded", "cache-hit"):
        with TemporaryDirectory(prefix="fp-db-seam-") as folder:
            exercise(api, sources.parent, Path(folder), phase)
        assert not Path(folder).exists()
    print("Both isolated imports closed")
