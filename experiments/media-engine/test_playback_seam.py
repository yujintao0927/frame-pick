"""Controlled local E01 playback interleavings. Run with the same inputs as test_playback_access."""

import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import e01_checks
import numpy as np
from streaming import digest
from test_playback_access import CONTRACT, Position, read_context, validate_position
from test_source_context import check, decode, load
from timeline import US, tick

LEFT = (800000, US)
RIGHT = (US, 1200000)
BOTH = (LEFT[0], RIGHT[1])
CHANGES = ("a", "j", "switch", "permissionVersion", "verificationEpoch", "rebind",
           "numeric-usable", "float-epoch", "float-permission")


def request(project, ids, grants, interval):
    if project.get("projectId") != CONTRACT["project"]["projectId"]:
        raise ValueError("PROJECT")
    start, stop = interval
    parts = []
    for c in project["clips"]:
        begin = max(start, c["startUs"])
        end = min(stop, c["startUs"] + c["outUs"] - c["inUs"])
        if begin >= end:
            continue
        shift = c["inUs"] - c["startUs"]
        source = c["assetId"]
        asset = ids[source]
        g = grants[asset]
        parts.append(Position(project["revision"], source, asset, c["id"],
                              (begin + shift, end + shift), (begin, end),
                              g["permissionVersion"], g["verificationEpoch"]))
    if not parts or sum(p.project[1] - p.project[0] for p in parts) != stop - start:
        raise ValueError("RANGE")
    return tuple(parts)


def attempt(root, scratch, state, parts, cache, hook, deliver, reads, *, fresh=None):
    def recheck():
        if fresh is not None:
            fresh(parts)
            return
        for p in parts:
            validate_position(p, state["selected"], state["ids"],
                              state["grants"].get(p.asset), (0, 2 * US))

    try:
        hook("initial")
        recheck()
        if parts in cache:
            result = cache[parts]
            hook("cache-hit")
            recheck()
        else:
            hook("before-open")
            recheck()
            with TemporaryDirectory(dir=scratch) as folder:
                chunks = []
                for i, p in enumerate(parts):
                    if i:
                        hook("between")
                    recheck()
                    reads.append(p.source)
                    if digest(root / "sources" / (p.source + ".mov")) != state["hashes"][p.source]:
                        raise ValueError("DIGEST")
                    chunks.append(read_context(root, p.source, p.span, recheck))
                pcm, codes = (np.concatenate(items) for items in zip(*chunks))
                pending = Path(folder) / "pending.npz"
                np.savez(pending, pcm=pcm, codes=codes)
                hook("decoded")
                recheck()
                with np.load(pending, allow_pickle=False) as data:
                    result = data["pcm"], data["codes"]
        recheck()
    except Exception:
        cache.pop(parts, None)
        raise
    cache[parts] = result
    deliver(*result)


def change(state, kind):
    if kind == "switch":
        state["selected"] = state["r1"]
    elif kind == "rebind":
        state["ids"]["j"] = "other-asset"
    else:
        g = state["grants"][state["ids"][kind if kind in ("a", "j") else "j"]]
        if kind in ("a", "j"):
            g["canRead"] = False
        elif kind == "numeric-usable":
            g["verification"]["usable"] = 1
        elif kind in ("float-epoch", "float-permission"):
            key = "verificationEpoch" if kind == "float-epoch" else "permissionVersion"
            g[key] = float(g[key])
        else:
            g[kind] += 1


def run(root, scratch):
    contract = load(Path(e01_checks.__file__).with_name("e01.json"))
    e01_checks.check_e01(contract)
    r1, r2 = contract["project"], contract["editedProject"]
    for project in (r1, r2):
        assert load(root / "evidence" / project["revision"] / "project.json") == project
    ids = {b["sourceId"]: b["assetId"] for b in contract["bindings"]}
    bindings = load(root / "evidence/bindings.json")
    assert len(bindings) == 10 and {b["sourceId"]: b["assetId"] for b in bindings} == ids
    hashes = {b["sourceId"]: b["digestRef"] for b in bindings}
    grants = {g["assetId"]: g for g in contract["current"]}
    initial = dict(selected=r2, r1=r1, ids=ids, grants=grants, hashes=hashes)

    def plan(span):
        return request(r2, ids, grants, span)

    both = plan(BOTH)
    for key in ("permissionVersion", "verificationEpoch"):
        changed = deepcopy(initial)
        change(changed, key)
        rebuilt = request(r2, ids, changed["grants"], BOTH)
        reads, deliver = [], Mock()
        with check.assertRaisesRegex(ValueError, "^SOURCE_CHANGED$"):
            attempt(root, scratch, changed, rebuilt, {}, lambda event: None, deliver, reads)
        assert not reads
        deliver.assert_not_called()
    assert [(p.source, p.asset, p.span) for p in both] == [
        ("a", "db-13", (1800000, 2000000)), ("j", "db-76", (0, 200000))]
    assert plan(LEFT) == both[:1] and plan(RIGHT) == both[1:]
    assert tick(US + 20, "1/48000") == 48001 and tick(US - 21, "1/48000") == 47999
    with check.assertRaisesRegex(ValueError, "^RANGE$"):
        plan((US, US))

    def reject(stage, kind, parts=both, warm=None):
        state = deepcopy(initial)
        cache = {} if warm is None else dict(warm)
        deliver, reads = Mock(), []
        seen = []

        def hook(event):
            if event == stage:
                seen.append(event)
                change(state, kind)
                if event == "decoded":
                    assert any(p.stat().st_size for p in scratch.rglob("*.npz"))

        reason = "ACCESS" if kind in ("a", "j", "numeric-usable") else "STALE"
        if kind == "rebind":
            reason = "BINDING"
        with check.assertRaisesRegex(ValueError, "^" + reason + "$"):
            attempt(root, scratch, state, parts, cache, hook, deliver, reads)
        assert seen == [stage] and not cache and not list(scratch.iterdir())
        deliver.assert_not_called()
        expected = {"between": ["a"], "decoded": ["a", "j"]}.get(stage, [])
        assert reads == expected, (stage, kind, reads)
        print(stage, kind, "warm" if warm else "cold", "read", reads, "delivered=0 cache=0 files=0")

    with patch("io.open") as opened, patch("builtins.open") as builtin, patch("subprocess.Popen") as proc:
        for stage in ("initial", "before-open"):
            for kind in CHANGES:
                reject(stage, kind)
        reject("initial", "j", plan((LEFT[0], US + 20)))
        reject("initial", "a", plan((US - 21, RIGHT[1])))
        for spy in (opened, builtin, proc):
            spy.assert_not_called()
    for kind in ("a", "j"):
        reject("between", kind)
    for kind in CHANGES:
        reject("decoded", kind)

    refs = {}
    for s in "aj":
        path = root / "sources" / (s + ".mov")
        assert digest(path) == hashes[s]
        refs[s] = decode(path, [(s, n) for n in range(50)])
    seam_cache = {}
    for parts, revoked, sources, samples, codes in (
        (plan((0, US)), "j", ["a"], refs["a"][48000:], np.arange(89, 114)),
        (plan((US, 3 * US)), "a", ["j"], refs["j"], np.arange(640, 690)),
        (plan(LEFT), "j", ["a"], refs["a"][86400:], np.arange(109, 114)),
        (plan(RIGHT), "a", ["j"], refs["j"][:9600], np.arange(640, 645)),
        (both, None, ["a", "j"], np.r_[refs["a"][86400:], refs["j"][:9600]],
         np.r_[109:114, 640:645]),
    ):
        state = deepcopy(initial)
        if revoked:
            change(state, revoked)
        # Listening reads existing sources only. No export permission is used.
        for p in parts:
            state["grants"][p.asset]["canRender"] = False
        deliver, reads = Mock(), []
        cache = seam_cache if parts == both else {}
        attempt(root, scratch, state, parts, cache, lambda event: None, deliver, reads)
        deliver.assert_called_once()
        pcm, actual = deliver.call_args.args
        np.testing.assert_array_equal(pcm, samples)
        np.testing.assert_array_equal(actual, codes)
        assert reads == sources and not list(scratch.iterdir())
        print("valid", sources, len(pcm), "samples", len(actual), "frames")
    deliver, reads = Mock(), []
    attempt(root, scratch, initial, both, seam_cache, lambda event: None, deliver, reads)
    deliver.assert_called_once()
    assert not reads and not list(scratch.iterdir())
    np.testing.assert_array_equal(deliver.call_args.args[0], np.r_[refs["a"][86400:], refs["j"][:9600]])
    np.testing.assert_array_equal(deliver.call_args.args[1], np.r_[109:114, 640:645])
    print("valid cache hit, no additional source reads")
    for kind in CHANGES:
        reject("initial", kind, warm=seam_cache)
        reject("cache-hit", kind, warm=seam_cache)


if __name__ == "__main__":
    if not __debug__ or not sys.dont_write_bytecode:
        raise ValueError("Run with -B and assertions enabled")
    with TemporaryDirectory(prefix="fp-seam-") as folder:
        run(Path(sys.argv[1]), Path(folder))
    assert not Path(folder).exists()
