"""Cross-package replay of the read-only caption handoff verifier.

Reads two complete main packages (input/ordinary/output) built from the same
contracts but with different registered r2 artifact IDs, plus optional real
media-engine independent receipts. Never modifies the supplied packages; all
mixed cases use fresh temporary copies or mixed metadata directories.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile

from e01_checks import require
from verify_caption_handoff import verify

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

    def negative(name, func):
        try:
            result = func()
        except (ValueError, AssertionError) as exc:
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
            for candidate in (c_output, b_output):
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

            foreign = copied_output("c_with_foreign_receipts", c_output)
            for path in receipts.values():
                shutil.copyfile(path, foreign / path.name)
            negative("receipts_foreign_on_c", lambda: verify(
                media, c_handoff, foreign, registration=c_ordinary, font=args.font))
            negative("receipts_foreign_explicit_on_c", lambda: verify(
                media, c_handoff, c_output, registration=c_ordinary,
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

            if all((c_output / f"{rev}-receipt.json").is_file() for rev in REVISIONS):
                swap = copied_output("c_receipt_r3_uses_donor", c_output)
                shutil.copyfile(receipts["r3"], swap / "r3-receipt.json")
                negative("package_c_r3_receipt_replaced_by_donor", lambda: verify(
                    media, c_handoff, swap, registration=c_ordinary, font=args.font))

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
