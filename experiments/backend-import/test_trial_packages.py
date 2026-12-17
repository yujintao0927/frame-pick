"""Read-only replay of two independently registered synthetic E01 packages."""
from copy import deepcopy
import json
import os
from pathlib import Path

import pytest

import trial


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


@pytest.fixture(params=["b", "c"])
def packages(request):
    root = os.environ.get("FP_TRIAL_PACKAGES")
    if not root:
        pytest.skip("set FP_TRIAL_PACKAGES to the directory containing b/ and c/")
    return Path(root) / request.param, Path(root) / ("c" if request.param == "b" else "b")


@pytest.mark.parametrize("rev", ["r2", "r3", "r4"])
def test_package_receipts(packages, rev, tmp_path, capsys):
    package, other = packages
    output = package / "output"
    source = package / "input" / (rev + ".json")
    request = read(source)
    compact = output / (rev + "-receipt.json")
    full = tmp_path / (rev + ".json")
    trial.main(["receipt", str(output / "report.json"), rev, str(full)])
    capsys.readouterr()
    video = output / read(full)["file"]
    checksum = trial.digest(video.read_bytes())

    def check(receipt, registration=package, movie=video):
        trial.main(["verify", str(source), str(receipt), "--video", str(movie),
                    "--registration", str(registration / "ordinary")])
        result = json.loads(capsys.readouterr().out)
        assert result["registration"] == "verified"
        assert result["jobId"] == request["jobId"]
        assert result["sha256"] == checksum

    for path in (compact, full):
        check(path)
        with pytest.raises(ValueError, match="BASE_REGISTRATION"):
            check(path, other)
        receipt = read(path)
        with pytest.raises(ValueError, match="INVALID_RECEIPT"):
            trial.verify(request, dict(receipt, extra=True), checksum)
        with pytest.raises(ValueError):
            trial.verify(request, dict(receipt, sourceArtifactId="another"), checksum)
        with pytest.raises(ValueError):
            trial.verify(request, receipt, "0" * 64)
    with pytest.raises(ValueError, match="jobId|sourceArtifactId"):
        check(other / "output" / compact.name)
    donor = trial.select_receipt(read(other / "output/report.json"), rev)
    with pytest.raises(ValueError, match="jobId|sourceArtifactId"):
        trial.verify(request, donor, checksum)
    if rev in ("r2", "r4"):
        wrong = "r4" if rev == "r2" else "r2"
        row = trial.select_receipt(read(output / "report.json"), wrong)
        assert row["sha256"] == checksum
        with pytest.raises(ValueError, match="revision"):
            check(output / (wrong + "-receipt.json"))
        with pytest.raises(ValueError, match="revision"):
            trial.verify(request, row, checksum)
        with pytest.raises(ValueError, match="FILE"):
            check(compact, movie=output / row["file"])

    minimal = read(compact)
    download = minimal.pop("download")
    trial.verify(request, minimal, checksum)
    expanded = dict(read(full), result=minimal["result"], download=download)
    trial.verify(request, expanded, checksum)
    for key, value in [("result", dict(minimal["result"], seq=True)),
                       ("download", dict(download, extra=1)),
                       ("download", dict(download, ETag=checksum))]:
        for original in (minimal, expanded):
            with pytest.raises(ValueError, match=key.upper()):
                trial.verify(request, dict(original, **{key: value}), checksum)
    for key, value in [("frames", 275.0), ("minIoU", 0), ("changedPixels", False),
                       ("binding", dict(expanded["binding"], extra=1))]:
        with pytest.raises(ValueError):
            trial.verify(request, dict(expanded, **{key: value}), checksum)
    for change in (dict(extra=True), dict(matched=0), dict(line=False)):
        bad = deepcopy(expanded)
        bad["glyphs"][0].update(change)
        with pytest.raises(ValueError, match="GLYPHS"):
            trial.verify(request, bad, checksum)
    altered = tmp_path / "altered.json"
    altered.write_text(json.dumps(dict(expanded, minIoU=0.99)), encoding="utf8")
    with pytest.raises(ValueError, match="RECEIPT_ROW"):
        check(altered)
    altered_video = tmp_path / "altered.mp4"
    altered_video.write_bytes(video.read_bytes() + b"x")
    with pytest.raises(ValueError, match="DIGEST"):
        check(compact, movie=altered_video)
    # Reject unknown fields even on either of the two unselected rows.
    for index in range(3):
        report = read(output / "report.json")
        report["runs"][index]["unknown"] = 1
        with pytest.raises(ValueError, match="INVALID_REPORT"):
            trial.select_receipt(report, rev)
