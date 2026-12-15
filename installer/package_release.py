"""Package the RAPID Windows portable build as local GitHub release assets."""

import argparse
import hashlib
import os
from pathlib import Path
import zipfile
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "RapidPy"))

from rapidpy_common import __version__
from rapidpy_common.labupdate.release import build_feed


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist" / "RapidPy")
    parser.add_argument("--out", type=Path, default=ROOT / "dist" / "release" / f"v{__version__}")
    parser.add_argument("--sign-with", type=Path, default=os.environ.get("RAPID_UPDATER_SIGNING_KEY") or None,
                        help="Path to the Tauri private key (or set RAPID_UPDATER_SIGNING_KEY)")
    parser.add_argument("--pubkey-file", type=Path)
    parser.add_argument("--notes-file", type=Path)
    args = parser.parse_args(argv)

    bundle = args.bundle.resolve()
    out = args.out.resolve()
    if (bundle.name not in {"RapidPy", "RapidPyMain"} or not (bundle / "RapidPyMain.exe").is_file()
            or not (bundle / "build_manifest.json").is_file()):
        parser.error("--bundle must be a built RapidPy folder containing its exe and build_manifest.json")
    if out.is_relative_to(bundle):
        parser.error("--out must be outside the application bundle")
    if args.sign_with:
        if not args.sign_with.is_file():
            parser.error("--sign-with must point to a private key file")
        if args.pubkey_file is None or args.notes_file is None:
            parser.error("signing requires --pubkey-file and --notes-file")
    elif args.pubkey_file is not None or args.notes_file is not None:
        parser.error("--pubkey-file and --notes-file require a signing key")

    archive_name = f"RapidPy-{__version__}-windows-x64"
    # A separate output directory per release keeps existing published assets intact.
    names = (f"{archive_name}.zip", f"{archive_name}.zip.sig", "latest.json", "SHA256SUMS.txt")
    if any((out / name).exists() for name in names):
        parser.error("--out already contains release assets. Choose a fresh output directory.")

    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".rapid-release-", dir=out.parent) as staging:
        stage = Path(staging)
        # The portable updater expects <folder>/<folder>.exe. Keep the
        # published archive layout even though the build directory changed.
        archive = stage / names[0]
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
            for file in sorted(bundle.rglob("*")):
                if file.is_file():
                    output.write(file, Path("RapidPyMain") / file.relative_to(bundle))
        if args.sign_with:
            build_feed(
                repo="Institute-for-Rock-Magnetism/RAPID", version=__version__, notes_file=args.notes_file,
                archives={"windows-x86_64": archive}, pubkey_file=args.pubkey_file,
                out=stage / "latest.json", sign_with=args.sign_with,
            )
        with archive.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        (stage / "SHA256SUMS.txt").write_text(f"{checksum}  {archive.name}\n", encoding="ascii")
        out.mkdir(exist_ok=True)
        for asset in sorted(stage.iterdir()):
            asset.rename(out / asset.name)
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
