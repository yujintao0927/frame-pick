"""Isolated E01 playback-time checks. No worker, database or contract changes."""

import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from unittest.mock import Mock, patch

import e01_checks
import numpy as np
from run import FF
from streaming import digest
from test_source_context import check, decode, load, locate
from timeline import Clip, US

CONTRACT = load(Path(e01_checks.__file__).with_name("e01.json"))
e01_checks.check_e01(CONTRACT)
SAVED = {r["assetId"]: (r["permissionVersion"], r["verificationEpoch"]) for r in CONTRACT["saved"]}


@dataclass(frozen=True)
class Position:
    revision: str
    source: str
    asset: str
    instance: str
    span: tuple
    project: tuple
    permission: int
    epoch: int


def validate_position(position, project, ids, grant, window):
    if project.get("projectId") != CONTRACT["project"]["projectId"]:
        raise ValueError("PROJECT")
    if not grant or grant.get("canRead") is not True or grant.get("assetId") != position.asset:
        raise ValueError("ACCESS")
    versions = (position.permission, position.epoch, grant.get("permissionVersion"),
                grant.get("verificationEpoch"))
    if any(type(v) is not int or not 0 < v < 2**53 for v in versions):
        raise ValueError("STALE")
    if (position.revision != project["revision"]
            or position.permission != grant["permissionVersion"]
            or position.epoch != grant["verificationEpoch"]):
        raise ValueError("STALE")
    verification = grant.get("verification")
    if (not isinstance(verification, dict) or verification.get("usable") is not True
            or verification != dict(assetId=position.asset, stage="verify", state="succeeded", usable=True)):
        raise ValueError("ACCESS")
    if ids.get(position.source) != position.asset:
        raise ValueError("BINDING")
    if SAVED.get(position.asset) != (position.permission, position.epoch):
        raise ValueError("SOURCE_CHANGED")
    clips = [Clip(c["id"], c["assetId"], c["inUs"], c["outUs"], c["startUs"])
             for c in project["clips"]]
    mapped = locate(clips, {position.asset: position.source}, position.source,
                    position.asset, position.instance, position.span)
    if (mapped == "source-only" or mapped != position.project
            or any(type(t) is not int for t in (*position.project, *window))):
        raise ValueError("POSITION")
    # Local test policy only. Never clamp a stale request to a smaller grant.
    if not window[0] <= position.span[0] < position.span[1] <= window[1]:
        raise ValueError("ACCESS")


def play(position, project, ids, grant, window, read):
    validate_position(position, project, ids, grant, window)
    result = read(position.source, position.span)
    validate_position(position, project, ids, grant, window)
    return result


def read_context(root, source, span, before_open):
    path = root / "sources" / (source + ".mov")
    begin, end = span
    command = FF + [
        "-ss", f"{begin / US:.6f}", "-i", path, "-t", f"{(end - begin) / US:.6f}",
    ]
    before_open()
    raw = subprocess.check_output(command + ["-vn", "-f", "s16le", "-"])
    # The tone repeats. Check the ten barcode bits on every frame of the actual seek.
    before_open()
    video = subprocess.check_output(command + [
        "-an", "-vf", "crop=320:16:0:0", "-pix_fmt", "gray", "-f", "rawvideo", "-",
    ])
    pixels = np.frombuffer(video, np.uint8).reshape(-1, 16, 320)
    codes = (pixels[:, 8, 16::32] > 128) @ (1 << np.arange(10))
    return np.frombuffer(raw, "<i2"), codes


def main(root):
    if not __debug__ or not sys.dont_write_bytecode:
        raise ValueError("Run with -B and assertions enabled")
    contract = CONTRACT
    r1, r2 = contract["project"], contract["editedProject"]
    for project in (r1, r2):
        assert load(root / "evidence" / project["revision"] / "project.json") == project
    bindings = load(root / "evidence/bindings.json")
    ids = {b["sourceId"]: b["assetId"] for b in contract["bindings"]}
    assert len(bindings) == 10 and {b["sourceId"]: b["assetId"] for b in bindings} == ids
    grants = {g["assetId"]: g for g in contract["current"]}
    grant = grants[ids["a"]]
    old = Position("r1", "a", "db-13", "a", (0, 2 * US), (0, 2 * US),
                   grant["permissionVersion"], grant["verificationEpoch"])
    now = replace(old, revision="r2", span=(US, 2 * US), project=(0, US))
    full, narrow = (0, 2 * US), (1200000, 1600000)
    valid = replace(now, span=narrow, project=(200000, 600000))
    previous = replace(valid, revision="r1", project=narrow)
    renewed = dict(grant, permissionVersion=old.permission + 1)
    refreshed = replace(valid, permission=renewed["permissionVersion"])
    denied = [
        ("old-full", old, grant, full, "STALE"),
        ("old-overlap", previous, grant, full, "STALE"),
        ("old-offset", replace(valid, project=narrow), grant, full, "POSITION"),
        ("deleted", replace(now, span=(0, US)), grant, full, "POSITION"),
        ("narrow-left", replace(now, span=(US, narrow[1]), project=(0, 600000)), grant, narrow, "ACCESS"),
        ("narrow-right", replace(now, span=(narrow[0], 2 * US), project=(200000, US)), grant, narrow, "ACCESS"),
        ("revoked", valid, dict(grant, canRead=False), full, "ACCESS"),
        ("numeric-usable", valid, dict(grant, verification=dict(grant["verification"], usable=1)), full, "ACCESS"),
        ("float-epoch", valid, dict(grant, verificationEpoch=float(old.epoch)), full, "STALE"),
        ("float-permission", valid, dict(grant, permissionVersion=float(old.permission)), full, "STALE"),
        ("unusable", valid, dict(grant, verification=dict(grant["verification"], usable=False)), full, "ACCESS"),
        ("permission", valid, renewed, narrow, "STALE"),
        ("rebuilt", refreshed, renewed, narrow, "SOURCE_CHANGED"),
        ("rebuilt-epoch", replace(valid, epoch=old.epoch + 1),
         dict(grant, verificationEpoch=old.epoch + 1), full, "SOURCE_CHANGED"),
        ("epoch", valid, dict(grant, verificationEpoch=old.epoch + 1), full, "STALE"),
        ("missing", replace(now, source="f", asset=ids["f"], instance="f"), grants.get(ids["f"]), full, "ACCESS"),
        ("wrong-source", replace(now, source="j"), grant, full, "BINDING"),
    ]
    read = Mock()
    with patch("io.open") as opened, patch("builtins.open") as builtin, patch("subprocess.Popen") as spawned:
        with check.assertRaisesRegex(ValueError, "^PROJECT$"):
            play(valid, dict(r2, projectId="other"), ids, grant, full, read)
        for label, cached, current, window, reason in denied:
            with check.assertRaisesRegex(ValueError, "^" + reason + "$", msg=label):
                play(cached, r2, ids, current, window, read)
            for spy in (read, opened, builtin, spawned):
                spy.assert_not_called()
    print("denied before media I/O:", len(denied) + 1, "reads=0 opens=0 processes=0")

    revoked = dict(grant)

    def revoke_during_read(source, span):
        revoked["canRead"] = False
        return b"late"

    late = Mock(wraps=revoke_during_read)
    with check.assertRaisesRegex(ValueError, "^ACCESS$"):
        play(valid, r2, ids, revoked, full, late)
    late.assert_called_once_with("a", narrow)
    print("single-source callback revoked access, result discarded")

    # Independent oracle under the original full-source grant, after all denial probes.
    path = root / "sources/a.mov"
    binding, = [b for b in bindings if b["sourceId"] == "a"]
    assert digest(path) == binding["digestRef"]
    reference = decode(path, [("a", n) for n in range(50)])
    for project, position, current, window, start, stop in (
        (r1, old, grant, full, 0, 96000),
        (r1, previous, grant, full, 57600, 76800),
        (r2, now, grant, full, 48000, 96000),
        (r2, valid, grant, narrow, 57600, 76800),
        (r2, valid, grant, full, 57600, 76800),
    ):
        def recheck():
            validate_position(position, project, ids, current, window)

        reader = Mock(wraps=lambda source, span: read_context(root, source, span, recheck))
        pcm, codes = play(position, project, ids, current, window, reader)
        reader.assert_called_once_with("a", position.span)
        np.testing.assert_array_equal(pcm, reference[start:stop])
        np.testing.assert_array_equal(codes, 64 + np.arange(start // 1920, stop // 1920))
        print(position.revision, "permission", position.permission, position.span, "->", position.project,
              len(pcm), "samples", len(codes), "frames")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
