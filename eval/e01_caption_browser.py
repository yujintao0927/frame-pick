"""FP04. Continue the isolated smoke.ps1 tab at r2, without -History."""
import argparse
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import time

from e01_captions import load, require, same, qc


def run(page, port, contracts, folder):
    url = f"http://127.0.0.1:{port}/e01.html"
    fixture = load(contracts / "caption-history.json")
    e01 = load(contracts / "e01.json")
    expected = dict(r1=e01["project"], r2=e01["editedProject"], r3=fixture["r3"], r4=fixture["r4"])
    raw = fixture["r4"]["caption"]["displayText"]
    seed = load(folder / "browser.json")
    qc.browser(seed, e01)
    output = folder / "lost-save.jsonl"

    def log(name, result):
        with output.open("a", encoding="utf8") as stream:
            print(json.dumps({name: result}, ensure_ascii=False), file=stream)
        print(name, flush=True)

    def browser(action, *options):
        return subprocess.check_output([os.environ.get("ORCA_CLI_COMMAND", "orca"), action,
                                        "--page", page, "--expect-url", url, *options],
                                       encoding="utf8", timeout=35)

    def inspect(expression):
        return json.loads(browser("eval", "--expression", "({value:(" + expression + ")})"))["value"]

    def wait(expression):
        until = time.monotonic() + 25
        while time.monotonic() < until:
            if inspect("Boolean(" + expression + ")"):
                return
            time.sleep(.2)
        raise TimeoutError(expression)

    def request(path, status=200, body=None, key=None):
        connection = HTTPConnection("127.0.0.1", port, timeout=20)
        try:
            headers = {"Content-Type": "application/json", "Idempotency-Key": key} if body else {}
            connection.request("POST" if body else "GET", "/api/v1/projects/synthetic-E01" + path,
                               json.dumps(body) if body else None, headers)
            reply = connection.getresponse()
            data = reply.read()
            require(reply.status == status, f"{path} {reply.status} expected {status}")
            if path.startswith("/artifacts/"):
                return reply.getheader("X-Revision"), data
            return qc.parse(data)
        finally:
            connection.close()

    def snapshot(rev, label):
        wait(f"document.querySelector('.snapshot')?.dataset.revision==='{rev}'"
             " && document.querySelector('input[type=file]:enabled')")
        state = inspect("""({
           snapshot:JSON.parse(document.querySelector('pre').textContent).snapshot,
           text:document.querySelector('.saved-text').textContent,
           original:document.querySelector('.snapshot .saved-text + p').textContent,
           undo:!!document.querySelector('.undo-caption'),
           media:!!document.querySelector('video,a[download],button.primary,.cue,.subtitle,.save-caption')
        })""")
        same(state["snapshot"], expected[rev], label)
        require(state["text"] == expected[rev]["caption"]["displayText"]
                and state["original"].endswith(raw) and not state["media"]
                and state["undo"] == (rev == "r3"), label)
        log(label, state)

    def reject_anchor(action):
        body = fixture[action]
        for field, value in (("clipId", "h-copy"), ("transcriptRef", "mock-h-expired"),
                             ("wordIds", ["check", "file", "format", "open"])):
            altered = dict(body, commands=[body["commands"][0] | {field: value}])
            reply = request("/edits", 422, altered, action + "-" + field)
            require(reply["code"] == "UNSUPPORTED_EDIT", field)
            same(request(""), expected[body["baseRevision"]], "rejected edit mutated head")
            log(action + "-" + field, reply["code"])

    require(not output.exists(), "use a fresh evidence folder")
    same(request(""), expected["r2"], "requires isolated r2")
    same(inspect("JSON.parse(document.querySelector('pre').textContent).artifacts"),
         seed["artifacts"], "wrong page")
    reject_anchor("save")
    browser("click", "--selector", ".correct-caption:enabled")
    wait("document.querySelector('.save-caption:enabled') && document.querySelector('.cue')")
    require(inspect("document.querySelector('.cue').textContent").replace("\n", "") ==
            expected["r3"]["caption"]["displayText"], "draft")
    same(request(""), expected["r2"], "draft persisted")
    # Record the real response, but never deliver it to the application before reload.
    inspect("""(() => {
      const send=window.fetch.bind(window)
      window.fetch=async (path,init)=>{
        const r=await send(path,init)
        if(!String(path).endsWith('/edits'))return r
        window.qcSave={status:r.status,body:JSON.parse(init.body),receipt:await r.json(),
                       key:new Headers(init.headers).get('Idempotency-Key')}
        return new Promise(()=>{})
      }
      return true
    })()""")
    browser("click", "--selector", ".save-caption:enabled")
    wait("window.qcSave")
    saved = inspect("window.qcSave")
    require(saved["status"] == 200 and saved["key"], "save")
    same(saved["body"], fixture["save"], "save body")
    same(saved["receipt"], fixture["saveReceipt"], "save receipt")
    log("undelivered", saved)
    browser("reload")
    snapshot("r3", "r3-after-lost-response")
    reject_anchor("undo")
    conflict = request("/edits", 409, fixture["save"], "independent-tab")
    require(conflict["code"] == "REVISION_CONFLICT" and conflict["currentRevision"] == "r3",
            "independent conflict")
    require(request("/edits", 409, fixture["undo"], saved["key"])["code"] == "KEY_CONFLICT",
            "same key different body")
    browser("click", "--selector", ".undo-caption:enabled")
    snapshot("r4", "undo")
    same(inspect("JSON.parse(document.querySelector('pre').textContent).captionWrite"),
         dict(request=fixture["undo"], receipt=fixture["undoReceipt"], current="r4"), "undo receipt")
    browser("reload")
    snapshot("r4", "r4-after-reload")
    for old in ("r2", "r3"):
        browser("click", "--selector", f"[data-history={old}]")
        wait(f"document.querySelector('.past')?.dataset.revision==='{old}'")
        text = inspect("document.querySelector('.past p').textContent")
        require(text == (raw if old == "r2" else fixture["r3"]["caption"]["displayText"]), "past")
        snapshot("r4", "r4-reading-" + old)
    same(request("/edits", 200, saved["body"], saved["key"]), saved["receipt"], "late replay")
    same(request(""), expected["r4"], "head rewound")
    for rev, project in expected.items():
        same(request("/revisions/" + rev), project, rev)
    for rev in ("r3", "r4"):
        error = request("/jobs", 422, dict(kind="export", baseRevision=rev), "reject-" + rev)
        require(error["code"] == "INVALID_EXPORT" and not {"jobId", "artifactId"} & error.keys(), rev)
    for item in seed["artifacts"]:
        rev = item["revision"]
        header, data = request("/artifacts/" + item["artifactId"])
        require(header == rev and data == (folder / (rev + ".mp4")).read_bytes(), "fixed download")
    log("r4-history-and-original-downloads", True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("page")
    parser.add_argument("port", type=int)
    parser.add_argument("contracts", type=Path)
    parser.add_argument("folder", type=Path)
    run(**vars(parser.parse_args()))
