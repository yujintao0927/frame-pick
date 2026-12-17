"""Explicit pytest replay with backend's disposable PostgreSQL fixture only."""
from contextlib import contextmanager
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import Mock

import imageio_ffmpeg
import pytest

from test_source_context import imported, locate, connect, Refused

# Independent r2 expectations, not inferred from the backend projection.
SEAM = (("a", (1_800_000, 2_000_000), (800_000, 1_000_000)),
        ("j", (0, 200_000), (1_000_000, 1_200_000)))


@contextmanager
def snapshot():
    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        yield db


def check(db, assets, parts=SEAM):
    for key, source, expected in parts:
        assert locate(db, "r2", key, assets[key], key, source) == expected


def decode(assets):
    chunks = []
    for key, (start, stop), _ in SEAM:
        with snapshot() as db:
            check(db, assets)
            original, = db.execute("""
                SELECT u.original FROM uploads u JOIN sources s ON s.upload=u.id
                WHERE s.source=%s AND s.can_read
            """, (key,)).fetchone()
        left, right = (us * 48000 // 1000000 for us in (start, stop))
        # MOV indexes can require seeking back from the end of the file.
        with TemporaryDirectory(prefix="fp-seam-") as folder:
            path = Path(folder) / "part.mov"
            path.write_bytes(original)
            pcm = subprocess.check_output([
                imageio_ffmpeg.get_ffmpeg_exe(), "-nostdin", "-v", "error", "-xerror",
                "-protocol_whitelist", "file", "-f", "mov", "-i", str(path),
                "-map", "0:a:0", "-af", f"atrim=start_sample={left}:end_sample={right}",
                "-f", "s16le", "pipe:1",
            ], timeout=10)
        assert len(pcm) == 9600 * 2
        chunks.append(pcm)
    return b"".join(chunks)


def test_delivery_requires_new_snapshot(imported):
    assets, _ = imported
    delivered = Mock()

    def finish(pending):
        with snapshot() as fresh:
            check(fresh, assets)
        delivered(pending)

    # The fixture owns this disposable cluster. No business DB or live route.
    with snapshot() as old:
        check(old, assets)
        pending = decode(assets)
        finish(pending)
        delivered.assert_called_once_with(pending)
        delivered.reset_mock()
        pending = decode(assets)
        with connect() as writer:
            assert writer.info.backend_pid != old.info.backend_pid
            assert writer.execute("UPDATE sources SET can_read=false WHERE source='j'").rowcount == 1
        check(old, assets)
        with snapshot() as fresh:
            check(fresh, assets, SEAM[:1])
        with pytest.raises(Refused, match="^ACCESS$"):
            finish(pending)
        delivered.assert_not_called()

        # Restoring a boolean cannot revive a selection made before a version change.
        with connect() as writer:
            assert writer.execute(
                "UPDATE sources SET can_read=true, version=version+1 WHERE source='j'"
            ).rowcount == 1
            assert writer.execute(
                "UPDATE assets SET epoch=epoch+1 WHERE id=%s", (assets["a"],)
            ).rowcount == 1
        check(old, assets)
        for side in (SEAM[:1], SEAM[1:]):
            with snapshot() as fresh, pytest.raises(Refused, match="^SOURCE_CHANGED$"):
                check(fresh, assets, side)
        with pytest.raises(Refused, match="^SOURCE_CHANGED$"):
            finish(pending)
        delivered.assert_not_called()
