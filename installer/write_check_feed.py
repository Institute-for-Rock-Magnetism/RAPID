"""Write an unsigned latest.json so an app's "Check for updates" can see a release.

Station installs are check-only: they report the new version and link to the
release, and only tools/install_windows_apps.ps1 switches the installed copy.
Without a signature the updater refuses to install, by design. Use
installer/package_release.py with a signing key for self-installing releases.

    python installer/write_check_feed.py --version 4.1.0 --notes-file notes.md \
        --url https://github.com/<org>/<repo>/releases/download/v4.1.0/<asset> --out latest.json
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", required=True)
    parser.add_argument("--notes-file", type=Path, required=True)
    parser.add_argument("--url", required=True, help="Windows x64 download for this release")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    notes = args.notes_file.read_text(encoding="utf-8").strip()
    if not 1 <= len(notes) <= 600:
        parser.error("release notes must be 1-600 characters")
    feed = {
        "version": args.version.removeprefix("v"),
        "notes": notes,
        "pub_date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "platforms": {"windows-x86_64": {"url": args.url, "signature": ""}},
    }
    args.out.write_text(json.dumps(feed, indent=2) + "\n", encoding="utf-8")
    print(args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
