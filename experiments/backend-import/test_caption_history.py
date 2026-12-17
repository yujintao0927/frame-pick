"""FP04. Single mock-h correction and append-only undo on disposable PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from threading import Barrier

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
import pytest

import projects
from service import connect
from test_e01 import EDIT, cluster, post, prepared


def command(undo=False):
    return dict(baseRevision="r3" if undo else "r2", groupId="undo-mock-pdf" if undo else "mock-pdf",
                commands=[dict(op="correctCaption", captionId="pdf", clipId="h", transcriptRef="mock-h",
                               wordIds=["check","format","file","open"],
                               displayText="第三步，复查 PDF 文牛是否能打开。" if undo else
                                           "第三步，复查 PDF 文件是否能打开。")])


@pytest.fixture
def client(prepared):
    with TestClient(projects.app) as api:
        assert post(api, "/edits", EDIT, "cut").status_code == 200
        yield api


def versions():
    with connect() as db:
        return db.execute("SELECT * FROM revisions ORDER BY id").fetchall()


def test_append_and_replay(client):
    def check_state(expected):
        assert versions() == expected
        assert client.get(projects.P).json() == expected[-1][1]
        with connect() as db:
            assert db.execute("SELECT count(*) FROM jobs").fetchone() == (0,)
            assert db.execute("SELECT id,revision,state,seq FROM exports").fetchall() == [
                ("job", "r1", "queued", 1)]

    before = versions()
    with TestClient(projects.app) as second:
        first_base = client.get(projects.P).json()
        second_base = second.get(projects.P).json()
        assert first_base == second_base == before[-1][1]
        assert first_base["revision"] == "r2"
        check_state(before)

        # The first page loses the response after commit. Recover using only its original request.
        dropped = post(client, "/edits", command(), "save")
        after_save = versions()
        assert after_save[:-1] == before and after_save[-1][0] == "r3"
        check_state(after_save)
        stale = post(second, "/edits", dict(command(), baseRevision=second_base["revision"]), "tab-b")
        assert stale.status_code == 409 and stale.json()["code"] == "REVISION_CONFLICT"
        assert stale.json()["currentRevision"] == "r3" and stale.json()["retryable"] is False
        check_state(after_save)

    saved = post(client, "/edits", command(), "save")
    assert dropped.status_code == 200 and dropped.json() == saved.json()
    assert saved.status_code == 200 and saved.json() == after_save[-1][-1]
    assert saved.json()["revision"] == "r3"
    assert saved.json()["invalidated"] == dict(oldUs=[[7137000,8917000]], newUs=[[7137000,8917000]])
    check_state(after_save)
    changed = command()
    changed["commands"][0]["displayText"] += "！"
    conflict = post(client, "/edits", changed, "save")
    assert conflict.status_code == 409 and conflict.json()["code"] == "KEY_CONFLICT"
    assert conflict.json()["retryable"] is False
    check_state(after_save)
    assert post(client, "/edits", command(True), "save").json()["code"] == "KEY_CONFLICT"
    check_state(after_save)
    undo = post(client, "/edits", command(True), "undo")
    assert undo.status_code == 200 and undo.json()["revision"] == "r4"
    after_undo = versions()
    assert after_undo[:-1] == after_save and after_undo[-1][0] == "r4"
    check_state(after_undo)
    repeated = post(client, "/edits", command(True), "undo")
    assert repeated.status_code == 200 and repeated.json() == undo.json()
    check_state(after_undo)
    replay = post(client, "/edits", command(), "save")
    assert replay.status_code == 200 and replay.json() == saved.json()
    check_state(after_undo)
    assert post(client, "/edits", EDIT, "cut").json() == before[1][-1]
    stale = post(client, "/edits", EDIT, "another-cut")
    assert stale.status_code == 409 and stale.json()["currentRevision"] == "r4"
    rows = versions()
    assert rows[:3] == after_save and len(rows) == 4
    assert client.get(projects.P).json() == rows[-1][1]
    for rev, snapshot, refs, key, edit, receipt in rows[2:]:
        assert snapshot == client.get(projects.P+"/revisions/"+rev).json()
        assert snapshot["caption"]["displayText"] == command(rev == "r4")["commands"][0]["displayText"]
        assert refs == before[1][2] and snapshot == dict(before[1][1], revision=rev, caption=snapshot["caption"])
        rejected = post(client, "/jobs", dict(kind="export",baseRevision=rev), rev)
        assert rejected.status_code == 422 and rejected.json()["code"] == "INVALID_EXPORT"
    with connect() as db:
        assert db.execute("SELECT id FROM exports").fetchall() == [("job",)]


@pytest.mark.parametrize("undo", [False, True])
@pytest.mark.parametrize("same_key", [False, True])
def test_parallel_caption_edits(client, undo, same_key):
    if undo:
        assert post(client, "/edits", command(), "save").status_code == 200
    before = versions()
    start = Barrier(2, timeout=8)

    def send(key):
        start.wait()
        return post(client, "/edits", command(undo), key)

    with ThreadPoolExecutor(2) as pool:
        first, second = sorted(pool.map(send, ["a","a" if same_key else "b"]), key=lambda r:r.status_code)
    assert first.status_code == 200
    if same_key:
        assert second.status_code == 200 and second.json() == first.json()
    else:
        assert second.status_code == 409 and second.json()["code"] == "REVISION_CONFLICT"
        assert second.json()["currentRevision"] == first.json()["revision"]
    assert versions()[:-1] == before


@pytest.mark.parametrize("undo", [False, True])
def test_reject_wrong_anchor_or_side_effects(client, undo):
    if undo:
        assert post(client, "/edits", command(), "save").status_code == 200
    before = versions()
    body = command(undo)
    cmd = body["commands"][0]
    for changes in (dict(clipId="h-copy"), dict(captionId="sent"), dict(transcriptRef="mock-h-old"),
                    dict(wordIds=["check","file","format","open"]), dict(wordIds=["check","file","open"]),
                    dict(wordIds=["check","file","file","open"]), dict(wordIds=[False]), dict(muted=True),
                    dict(inUs=0), dict(styleRef="other"), dict(displayText=cmd["displayText"].replace(" PDF ","PDF")),
                    dict(displayText=command(not undo)["commands"][0]["displayText"])):
        bad = dict(body,commands=[dict(cmd, **changes)])
        assert post(client, "/edits", bad, "attempt").status_code == 422
    assert post(client, "/edits", dict(body, groupId="tab-b"), "attempt").status_code == 422
    assert versions() == before
    with connect() as db:
        db.execute("UPDATE sources SET can_read=false WHERE source='h'")
    assert post(client, "/edits", body, "attempt").json()["code"] == "SOURCE_NOT_AVAILABLE"
    assert versions() == before


def test_undo_checks_parent(client):
    assert post(client, "/edits", command(), "save").status_code == 200
    with connect() as db:
        db.execute("UPDATE revisions SET snapshot=jsonb_set(snapshot,'{clips,4,startUs}','7000001') "
                   "WHERE id='r2'")
    before = versions()
    assert post(client, "/edits", command(True), "undo").json()["code"] == "BASE_CHANGED"
    assert versions() == before


@pytest.mark.parametrize("change,code", [
    (dict(assetId="i"), "BASE_CHANGED"),
    (dict(id="h-copy"), "BASE_CHANGED"),
    (dict(inUs=140000), "STALE_CAPTION"),
    (dict(outUs=1900000), "STALE_CAPTION"),
])
def test_caption_requires_intact_source_clip(client, change, code):
    project = client.get(projects.P).json()
    next(c for c in project["clips"] if c["id"] == "h").update(change)
    with connect() as db:
        db.execute("UPDATE revisions SET snapshot=%s WHERE id='r2'", (Jsonb(project),))
    before = versions()
    response = post(client, "/edits", command(), "save")
    assert response.status_code == 409 and response.json()["code"] == code
    assert versions() == before


if os.getenv("FP_CAPTION_HISTORY"):
    def test_shared_history(prepared):
        path = Path(os.environ["FP_CAPTION_HISTORY"])
        history = json.loads(path.read_text(encoding="utf8"))
        e01 = json.loads(path.with_name("e01.json").read_text(encoding="utf8"))
        captions = json.loads(path.with_name("captions.json").read_text(encoding="utf8"))
        words = [dict(id=i, transcriptRef="mock-h", begin=a, end=b, text=t)
                 for i,a,b,t in projects.MOCK_H]
        assert words == [w for w in captions["words"] if w["transcriptRef"] == "mock-h"]
        with connect() as db:
            db.execute("UPDATE revisions SET snapshot=%s WHERE id='r1'", (Jsonb(e01["project"]),))
        with TestClient(projects.app) as api:
            assert post(api, "/edits", e01["edit"], "cut").json() == e01["receipt"]
            for step in history["edits"]:
                result = post(api, "/edits", history[step["body"]], step["key"])
                assert result.status_code == step["status"]
                if "receipt" in step:
                    assert result.json() == history[step["receipt"]]
                else:
                    assert result.json()["code"] == step["code"]
                    assert result.json().get("currentRevision") == step.get("currentRevision")
                assert api.get(projects.P).json() == history[step["head"]]
            assert [row[0] for row in versions()] == history["history"]
            assert api.get(projects.P+"/revisions/r2").json() == e01["editedProject"]
            assert api.get(projects.P+"/revisions/r3").json() == history["r3"]
