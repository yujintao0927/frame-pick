"""Isolated probes. Run with Python 3.10+, Node and FFmpeg. No service or network."""
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
FF = sys.argv[1] if len(sys.argv) > 1 else "ffmpeg"


def timeline():
    doc = (HERE.parent / "07-backend.md").read_text(encoding="utf8")
    project, edit = map(json.loads, re.findall(r"```json\s*(.*?)```", doc, re.S))
    a, b = project["clips"]
    anchor = project["overlays"][0]["anchor"]
    cmd, = edit["commands"]
    assert edit["baseRevision"] == project["revision"]
    assert cmd["op"] == "rippleDelete" and cmd["clipId"] == a["id"]
    assert cmd["fromSourceUs"] == a["inUs"] < cmd["toSourceUs"] < a["outUs"]
    assert anchor["clipId"] == b["id"] and b["inUs"] <= anchor["sourceUs"] < b["outUs"]

    def positions(start):
        return [start + t - b["inUs"] for t in (b["outUs"], anchor["sourceUs"])]

    expected = [positions(b["startUs"]), positions(a["outUs"] - cmd["toSourceUs"])]
    js = """
    const [p,e] = JSON.parse(require('fs').readFileSync(0,'utf8'));
    const [a,b] = p.clips, [c] = e.commands;
    function read() {
      return [b.outUs, p.overlays[0].anchor.sourceUs].map(t => b.startUs + t - b.inUs);
    }
    const before = read();
    b.startUs -= c.toSourceUs - c.fromSourceUs;
    console.log(JSON.stringify([before,read()]));
    """
    result = subprocess.check_output(["node", "-e", js], input=json.dumps([project, edit]).encode())
    assert json.loads(result) == expected == [[9000000, 6000000], [8000000, 5000000]]
    print("timeline", expected)


def leases():
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "test.db"
        a, b = [sqlite3.connect(path, isolation_level=None) for _ in range(2)]
        try:
            a.executescript("""
                CREATE TABLE job(id INTEGER PRIMARY KEY, epoch INTEGER, expiry INTEGER, state TEXT);
                INSERT INTO job VALUES(1,0,0,'queued');
            """)
            claim = """UPDATE job SET epoch=epoch+1, expiry=?+10, state='running'
                       WHERE id=1 AND (state='queued' OR (state='running' AND expiry<=?))"""
            finish = """UPDATE job SET state='done' WHERE id=1 AND state='running'
                        AND epoch=? AND expiry>?"""
            counts = [a.execute(claim, (1, 1)).rowcount, b.execute(claim, (2, 2)).rowcount,
                      a.execute(finish, (1, 11)).rowcount,
                      b.execute(claim, (11, 11)).rowcount, a.execute(finish, (1, 12)).rowcount,
                      b.execute(finish, (2, 12)).rowcount, b.execute(finish, (2, 13)).rowcount]
            assert counts == [1, 0, 0, 1, 0, 1, 0]
            print("lease", sqlite3.sqlite_version, counts)
        finally:
            a.close()
            b.close()


def media():
    def raw(source, graph, output):
        return subprocess.check_output([FF, "-nostdin", "-v", "error", "-f", "lavfi", "-i", source,
                                        "-filter_complex", graph, *output.split(), "pipe:1"])

    # Drop frames without resetting timestamps. Compare decoded payload, not encoded bytes.
    video = "testsrc=size=64x48:rate=30000/1001:duration=3,select='not(eq(mod(n,5),1))'"
    vout = "-fps_mode passthrough -pix_fmt rgb24 -f rawvideo"
    frames = raw(video, "[0:v]null", vout)
    audio = "sine=frequency=997:sample_rate=48000:duration=3"
    samples = raw(audio, "[0:a]anull", "-f s16le")
    assert len(frames) == 72 * 64 * 48 * 3 and len(samples) == 144000 * 2
    for cut in ("1.001", "1.017"):
        left = len(raw(video, f"[0:v]trim=end={cut}", vout)) // (64 * 48 * 3)
        # First frame at or after cut in the original 1001/30000 time base.
        ms = int(cut.replace(".", ""))
        tick = (ms * 30 + 1000) // 1001
        exact = len(raw(video, f"[0:v]trim=end_pts={tick}", vout)) // (64 * 48 * 3)
        assert exact == sum(n % 5 != 1 for n in range(tick))
        boundary = exact * 64 * 48 * 3
        assert raw(video, f"[0:v]trim=end_pts={tick}", vout) == frames[:boundary]
        assert raw(video, f"[0:v]trim=start_pts={tick}", vout) == frames[boundary:]
        print("left frames (seconds, explicit PTS)", left, exact)
        for src, out, ref, prefix in [(video, vout, frames, ""), (audio, "-f s16le", samples, "a")]:
            kind = prefix or "v"
            graph = (f"[0:{kind}]{prefix}split[l][r];"
                     f"[l]{prefix}trim=end={cut},{prefix}setpts=PTS-STARTPTS[x];"
                     f"[r]{prefix}trim=start={cut},{prefix}setpts=PTS-STARTPTS[y];"
                     f"[x][y]concat=n=2:v={int(not prefix)}:a={int(bool(prefix))}")
            assert raw(src, graph, out) == ref, (kind, cut)
        print("split", cut, "72 RGB frames, 144000 PCM samples identical")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    timeline()
    leases()
    media()
