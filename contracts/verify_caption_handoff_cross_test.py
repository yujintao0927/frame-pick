"""Cross-package replay of the read-only caption handoff verifier.

Reads two complete main packages (input/ordinary/output) built from the same
contracts but with different registered r2 artifact IDs, plus optional real
media-engine independent receipts. Never modifies the supplied packages; all
mixed cases use fresh temporary copies or mixed metadata directories.
"""
import argparse
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile

from e01_checks import require
from verify_caption_handoff import check_receipts, check_registration, verify
from verify_caption_trial import load_fixtures

REVISIONS = ("r2", "r3", "r4")


def read(path):
    return json.loads(Path(path).read_text(encoding="utf8"))


def digest(path):
    h = sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def snapshot(folder):
    folder = Path(folder)
    return {str(p.relative_to(folder)): digest(p)
            for p in sorted(folder.rglob("*")) if p.is_file()}


def package_parts(folder):
    root = Path(folder).resolve()
    return root / "input", root / "ordinary", root / "output"


def check_package(root, label):
    handoff, ordinary, output = package_parts(root)
    for path in (handoff, ordinary, output):
        require(path.is_dir(), f"MISSING_{label}_{path.name.upper()}")
    require((handoff / "base.mp4").is_file(), f"MISSING_{label}_BASE")
    report = read(output / "report.json")
    return handoff, ordinary, output, report


def run(args):
    media = args.media.resolve()
    c_handoff, c_ordinary, c_output, c_report = check_package(args.package_c, "C")
    b_handoff, b_ordinary, b_output, b_report = check_package(args.package_b, "B")
    c_source = read(c_handoff / "r2.json")["sourceArtifactId"]
    b_source = read(b_handoff / "r2.json")["sourceArtifactId"]
    require(c_source != b_source, "PACKAGE_IDS_NOT_DISTINCT")
    base_c, base_b = digest(c_handoff / "base.mp4"), digest(b_handoff / "base.mp4")
    require(base_c == base_b, "PACKAGE_BASE_BYTES_DIFFER")
    print(f"precondition: base sha256={base_c[:12]} same bytes; "
          f"registration ids {c_source[:12]} != {b_source[:12]}")

    originals = [Path(args.package_c).resolve(), Path(args.package_b).resolve()]
    if args.receipt_dir:
        originals.append(args.receipt_dir.resolve())
    before = {str(path): snapshot(path) for path in originals}

    accepted, rejected = [], []

    def positive(name, func):
        result = func()
        accepted.append(name)
        print(f"accepted {name}: source={result['sourceArtifactId'][:12]} "
              f"receipts={result.get('receipts')}")

    def negative(name, func, expected=None):
        try:
            result = func()
        except (ValueError, AssertionError) as exc:
            if expected is not None and str(exc) != expected:
                raise AssertionError(f"{name}: expected {expected}, got {exc}") from exc
            rejected.append((name, str(exc)))
            print(f"rejected {name}: {exc}")
        else:
            raise AssertionError(f"{name}: unexpectedly accepted: {result}")

    positive("package_c", lambda: verify(
        media, c_handoff, c_output, registration=c_ordinary, font=args.font))
    positive("package_b", lambda: verify(
        media, b_handoff, b_output, registration=b_ordinary, font=args.font))

    negative("registration_whole_from_b_on_c", lambda: verify(
        media, c_handoff, c_output, registration=b_ordinary, font=args.font))
    negative("registration_whole_from_c_on_b", lambda: verify(
        media, b_handoff, b_output, registration=c_ordinary, font=args.font))
    negative("output_report_from_b_on_c", lambda: verify(
        media, c_handoff, b_output, registration=c_ordinary, font=args.font))
    negative("output_report_from_c_on_b", lambda: verify(
        media, b_handoff, c_output, registration=b_ordinary, font=args.font))

    with tempfile.TemporaryDirectory(prefix="fp-handoff-cross-") as work:
        root = Path(work)

        e01, _, _, trial = load_fixtures()
        reg = root / "registration"
        reg.mkdir()
        shutil.copyfile(c_ordinary / "r2.json", reg / "r2.json")
        evidence = read(c_ordinary / "r2-receipt.json")
        other = read(b_ordinary / "r2-receipt.json")

        def reject_field(name, original, path, value, target, check, reason):
            data = deepcopy(original)
            obj = data
            for part in path[:-1]:
                obj = obj[part]
            obj[path[-1]] = value
            target.write_text(json.dumps(data), encoding="utf8")
            negative(name, check, reason)

        def registration():
            check_registration(reg, c_source, base_c, trial, e01, digest)

        for path, value in [
            (("unknown",), True),
            (("planId",), "bad"),
            (("bindings", 0, "unknown"), 1),
            (("bindings", 0, "durationUs"), 1),
            (("bindings", 0, "permissionVersion"), True),
            (("bindings",), other["bindings"]),
            (("current",), other["current"]),
            (("current", 0), evidence["current"][1]),
            (("current", 0, "canRender"), 1),
            (("current", 0, "canRead"), False),
            (("current", 0, "verificationEpoch"), True),
            (("current", 0, "verification", "error"), None),
            (("current", 0, "verification", "usable"), 1),
            (("renderResult", "assetIds"), other["renderResult"]["assetIds"]),
            (("renderResult", "epoch"), True),
            (("renderResult", "unknown"), True),
            (("verifyResult", "warnings"), ["error"]),
            (("verifyResult", "frames"), 275.0),
            (("verifyResult", "unknown"), True),
        ]:
            reject_field("registration_" + ".".join(map(str, path)), evidence, path,
                         value, reg / "r2-receipt.json", registration, "BASE_RECEIPT")

        shutil.copyfile(c_ordinary / "r2-receipt.json", reg / "r2-receipt.json")
        reject_field("registration_job_unknown", read(c_ordinary / "r2.json"),
                     ("job", "unknown"), True, reg / "r2.json", registration,
                     "BASE_REGISTRATION")

        for index, rev in enumerate(REVISIONS):
            # An unknown field must invalidate even a non-target report row.
            bad_report = deepcopy(c_report)
            bad_report["runs"][index]["unknown"] = True
            folder = root / ("report_" + rev)
            folder.mkdir()
            (folder / "report.json").write_text(json.dumps(bad_report), encoding="utf8")
            for row in c_report["runs"]:
                shutil.copyfile(c_output / row["file"], folder / row["file"])
            negative("report_unknown_" + rev, lambda: verify(
                media, c_handoff, folder, registration=c_ordinary, font=args.font),
                "INVALID_RECEIPT")

        def mixed_registration(name, entry_from, receipt_from, package):
            folder = root / name
            folder.mkdir()
            handoff, _, output = package_parts(package)
            shutil.copyfile(entry_from / "r2.json", folder / "r2.json")
            shutil.copyfile(receipt_from / "r2-receipt.json", folder / "r2-receipt.json")
            negative(name, lambda: verify(
                media, handoff, output, registration=folder, font=args.font))

        mixed_registration("registration_entry_from_b", b_ordinary, c_ordinary,
                           args.package_c)
        mixed_registration("registration_receipt_from_b", c_ordinary, b_ordinary,
                           args.package_c)
        mixed_registration("registration_entry_from_c", c_ordinary, b_ordinary,
                           args.package_b)

        receipt_dir = args.receipt_dir.resolve() if args.receipt_dir else None
        if receipt_dir is None:
            for candidate in (b_output, c_output):
                if all((candidate / f"{rev}-receipt.json").is_file() for rev in REVISIONS):
                    receipt_dir = candidate
                    break
        if receipt_dir is not None:
            receipts = {rev: receipt_dir / f"{rev}-receipt.json" for rev in REVISIONS}
            require(all(path.is_file() for path in receipts.values()), "MISSING_RECEIPTS")
            donor_handoff = args.receipt_handoff.resolve() if args.receipt_handoff else None
            if donor_handoff is None and (receipt_dir.parent / "input").is_dir():
                donor_handoff = receipt_dir.parent / "input"
            if donor_handoff is not None:
                positive("receipt_donor", lambda: verify(
                    media, donor_handoff, receipt_dir, receipts=receipt_dir,
                    font=args.font))
                donor_report = read(receipt_dir / "report.json")
                require(donor_report["runs"][0]["sha256"]
                        == donor_report["runs"][2]["sha256"], "DONOR_R2_R4_BYTES_DIFFER")

            def copied_output(name, source_output):
                target = root / name
                shutil.copytree(source_output, target)
                return target

            # Both packages may ship receipts. Never count self-replay as foreign.
            donor_source = read(receipts["r2"])["sourceArtifactId"]
            if donor_source == c_source:
                target_input, target_output, target_reg = b_handoff, b_output, b_ordinary
            else:
                target_input, target_output, target_reg = c_handoff, c_output, c_ordinary
            foreign = copied_output("foreign_receipts", target_output)
            for path in receipts.values():
                shutil.copyfile(path, foreign / path.name)
            negative("receipts_foreign", lambda: verify(
                media, target_input, foreign, registration=target_reg, font=args.font))
            negative("receipts_foreign_explicit", lambda: verify(
                media, target_input, target_output, registration=target_reg,
                receipts=receipt_dir, font=args.font))

            if donor_handoff is not None:
                swap = copied_output("donor_receipt_r4_uses_r2", receipt_dir)
                shutil.copyfile(receipts["r2"], swap / "r4-receipt.json")
                negative("donor_r4_receipt_replaced_by_r2", lambda: verify(
                    media, donor_handoff, swap, font=args.font))
                swap = copied_output("donor_receipt_r3_uses_r2", receipt_dir)
                shutil.copyfile(receipts["r2"], swap / "r3-receipt.json")
                negative("donor_r3_receipt_replaced_by_r2", lambda: verify(
                    media, donor_handoff, swap, font=args.font))
                partial = copied_output("donor_receipt_missing_r3", receipt_dir)
                (partial / "r3-receipt.json").unlink()
                negative("donor_receipt_missing_r3", lambda: verify(
                    media, donor_handoff, partial, font=args.font))

            if all((target_output / f"{rev}-receipt.json").is_file() for rev in REVISIONS):
                swap = copied_output("r3_uses_donor", target_output)
                shutil.copyfile(receipts["r3"], swap / "r3-receipt.json")
                negative("r3_receipt_replaced_by_donor", lambda: verify(
                    media, target_input, swap, registration=target_reg, font=args.font))

        # Exercise the exact report rows as independent receipts. Only metadata
        # is copied. Both original reports and all MP4s passed verify() above.
        rows = root / "rows"
        rows.mkdir()
        requests = {rev: read(c_handoff / f"{rev}.json") for rev in REVISIONS}
        results = {r["revision"]: {"sha256": digest(c_output / r["file"])}
                   for r in c_report["runs"]}
        for row in c_report["runs"]:
            (rows / (row["revision"] + "-receipt.json")).write_text(
                json.dumps(row), encoding="utf8")
        positive("full_rows", lambda: verify(
            media, c_handoff, c_output, registration=c_ordinary, receipts=rows, font=args.font))

        def receipt_check():
            check_receipts(c_output, rows, requests, trial, c_report, results)

        target = rows / "r3-receipt.json"
        full = c_report["runs"][1]
        for path, value, reason in [
            (("unknown",), 0, "INVALID_RECEIPT"),
            (("glyphs", 0, "unknown"), True, "RECEIPT_ROW"),
            (("minGlyphCoverage",), 0, "RECEIPT_ROW"),
            (("jobId",), b_report["runs"][1]["jobId"], "RECEIPT_ROW"),
            (("result",), {}, "RESULT"),
            (("download",), {}, "DOWNLOAD"),
        ]:
            reject_field("full_" + ".".join(map(str, path)), full, path, value,
                         target, receipt_check, reason)
        compact_path = c_output / "r3-receipt.json"
        if compact_path.is_file():
            compact = read(compact_path)
            if "result" in compact and "glyphs" not in compact:
                # Optional projections must be checked when present on either side.
                without_download = {k: v for k, v in compact.items() if k != "download"}
                target.write_text(json.dumps(without_download), encoding="utf8")
                receipt_check()
                extended = dict(full, result=compact["result"])
                target.write_text(json.dumps(extended), encoding="utf8")
                receipt_check()
                augmented = deepcopy(c_report)
                augmented["runs"][1]["result"] = dict(compact["result"], seq=1 + compact["result"]["seq"])
                negative("inconsistent_result_seq", lambda: check_receipts(
                    c_output, rows, requests, trial, augmented, results), "RECEIPT_result")
                for path, value, reason in [
                    (("unknown",), 0, "INVALID_RECEIPT"),
                    (("frames",), 275, "INVALID_RECEIPT"),
                    (("result", "unknown"), 0, "RESULT"),
                    (("result", "seq"), True, "RESULT"),
                    (("result", "sha256"), base_c, "RESULT"),
                    (("result", "artifactId"), b_report["runs"][1]["jobId"], "RESULT"),
                    (("download", "unknown"), True, "DOWNLOAD"),
                    (("download", "X-Revision"), "r4", "DOWNLOAD"),
                    (("download", "ETag"), base_c, "DOWNLOAD"),
                ]:
                    if path[0] == "download" and "download" not in compact:
                        continue
                    reject_field("compact_" + ".".join(map(str, path)), compact,
                                 path, value, target, receipt_check, reason)
                target.write_text('{"revision":"r3",' + json.dumps(compact)[1:], encoding="utf8")
                negative("duplicate_key", receipt_check, "DUPLICATE_KEY")

        after = {str(path): snapshot(path) for path in originals}
        require(before == after, "ORIGINAL_PACKAGE_CHANGED")

    print(f"cross-package: {len(accepted)} positive accepted, "
          f"{len(rejected)} negative rejected as expected; originals unchanged")
    return len(rejected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("media", type=Path, help="trusted 37eabea experiments/media-engine directory")
    parser.add_argument("package_c", type=Path,
                        help="complete package root containing input/, ordinary/, output/")
    parser.add_argument("package_b", type=Path,
                        help="second complete package with identical base bytes and different IDs")
    parser.add_argument("--receipt-dir", type=Path,
                        help="real media output directory containing r2/r3/r4-receipt.json")
    parser.add_argument("--receipt-handoff", type=Path,
                        help="handoff input directory matching --receipt-dir")
    parser.add_argument("--font", type=Path, help="font path (default FP_FONT)")
    args = parser.parse_args()
    run(args)
