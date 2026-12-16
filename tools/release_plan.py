"""Decide whether a repository's current version needs a release, and write its notes.

A push releases version X.Y.Z when no vX.Y.Z tag exists. CHANGELOG.md must then hold

    ## X.Y.Z · <verified status>

    - What changed.

because every release states its verified status. Used by .github/workflows/release.yml
and module-release.yml; run it here to preview a release:

    python tools/release_plan.py --module xyz_control --out .tmp/release
"""
import argparse
import hashlib
import json
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
ORG = "Institute-for-Rock-Magnetism"
NOTES_LIMIT = 600  # The updater refuses longer notes.


def repository(module):
    if module == "rapid_main":
        return "RAPID"
    return "rapidpy-" + module.replace("_", "-").removeprefix("rapidpy-")


def module_root(module):
    return ROOT if module == "rapid_main" else ROOT / "RapidPy" / module


def module_version(module):
    # RAPID's suite version is the shared backend's.
    folder = module_root("rapidpy_common" if module == "rapid_main" else module)
    package = folder / folder.name
    source = (package if package.is_dir() else folder) / "__init__.py"
    match = re.search(r'^__version__ = "(\d+\.\d+\.\d+)"', source.read_text(encoding="utf-8"), re.MULTILINE)
    if match is None:
        raise SystemExit(f"{source} states no X.Y.Z version.")
    return match[1]


def app_info(module):
    """Exe and window name from tools/windows_apps.psd1; None for a library."""
    text = (ROOT / "tools/windows_apps.psd1").read_text(encoding="utf-8-sig")
    match = re.search(rf"^\s*{module} = @\{{ Exe = '([^']+)'.*? Name = '([^']+)'(.*)\}}", text, re.MULTILINE)
    return None if match is None or "Retired" in match[3] else (match[1], match[2])


def changelog(module, version):
    path = module_root(module) / "CHANGELOG.md"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    match = re.search(rf"^## {re.escape(version)} · (.+?)\s*\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    if match is None or not match[2].strip():
        raise SystemExit(f"Add '## {version} · <verified status>' and what changed to {path.name} before releasing.")
    return match[1], match[2].strip()


def git(folder, *args):
    return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True, text=True).stdout.strip()


def released(module, version):
    return bool(git(ROOT, "ls-remote", "--tags", f"https://github.com/{ORG}/{repository(module)}.git",
                    f"refs/tags/v{version}"))


def module_table():
    rows = []
    for folder in sorted(path.parent for path in (ROOT / "RapidPy").glob("*/.git")):
        version, repo = module_version(folder.name), repository(folder.name)
        rows.append(f"| [{repo}](https://github.com/{ORG}/{repo}) | {version} | `{git(folder, 'rev-parse', '--short=7', 'HEAD')}` |")
    return "\n".join(rows)


def asset_name(module, version):
    if module == "rapid_main":
        return f"RapidPy-{version}-windows-x64.zip"
    app = app_info(module)
    return app and f"{app[0]}-{version}-windows-x64.zip"


def plan(module):
    version = module_version(module)
    app = app_info(module)
    needed = not released(module, version)
    result = dict(module=module, repository=repository(module), version=version, tag=f"v{version}",
                  asset=asset_name(module, version) or "", needed=needed)
    try:
        status, changes = changelog(module, version)
    except SystemExit:
        if needed:
            raise
        status, changes = "already released", ""
    name = "RAPID" if module == "rapid_main" else app[1] if app else repository(module)
    return result | dict(name=name, status=status, changes=changes, title=f"{name} {version} ({status})")


def plain(markdown):
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", markdown)
    return " ".join(re.sub(r"^[-*#]+\s+|\*\*|`", "", text, flags=re.MULTILINE).split())


def write_notes(info, out):
    body = f"Status: **{info['status']}**.\n\n{info['changes']}\n"
    if info["module"] == "rapid_main":
        body += f"""
## Install

On the station, from an updated checkout:

```powershell
git pull
```

```powershell
git submodule update --init --recursive
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File tools\\build_and_install_all.ps1
```

`{info['asset']}` is the portable copy. It checks for updates but doesn't install them.

## Modules

| Module | Version | Commit |
| --- | --- | --- |
{module_table()}
"""
    elif info["asset"]:
        commits = ", ".join(f"{repository(name)} `{git(ROOT / 'RapidPy' / name, 'rev-parse', '--short=7', 'HEAD')}`"
                            for name in ("rapidpy_common",))
        body += (f"\n## Install\n\nUnzip `{info['asset']}` and run the app inside. It includes {commits}. "
                 f"On the station, install the whole suite from [RAPID](https://github.com/{ORG}/RAPID) instead.\n")
    else:
        body += f"\nThis is a library. It ships inside the apps built from [RAPID](https://github.com/{ORG}/RAPID).\n"
    (out / "notes.md").write_text(body, encoding="utf-8", newline="\n")


def package(info, bundle, out):
    """Zip the app folder and write its checksum and update feed."""
    folder = "RapidPyMain" if info["module"] == "rapid_main" else app_info(info["module"])[0]
    archive = out / info["asset"]
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as output:
        for file in sorted(path for path in bundle.rglob("*") if path.is_file()):
            output.write(file, Path(folder) / file.relative_to(bundle))
    with archive.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    (out / "SHA256SUMS.txt").write_text(f"{checksum}  {archive.name}\n", encoding="ascii", newline="\n")
    notes = f"{info['name']} {info['version']}. Status: {info['status']}. {plain(info['changes'])}"
    if len(notes) > NOTES_LIMIT:
        notes = notes[:NOTES_LIMIT - 1].rsplit(" ", 1)[0] + "…"
    url = f"https://github.com/{ORG}/{info['repository']}/releases/download/{info['tag']}/{archive.name}"
    # Unsigned, so the button reports the version and links to it but never installs.
    feed = {"version": info["version"], "notes": notes,
            "pub_date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "platforms": {"windows-x86_64": {"url": url, "signature": ""}}}
    (out / "latest.json").write_text(json.dumps(feed, indent=2) + "\n", encoding="utf-8", newline="\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--module", required=True, help="Folder under RapidPy; rapid_main means the RAPID suite")
    parser.add_argument("--bundle", type=Path, help="Built app folder to package")
    parser.add_argument("--out", type=Path, help="Write notes.md, and with --bundle the zip, checksum and feed")
    args = parser.parse_args(argv)
    if not (module_root(args.module) / ".git").exists():
        parser.error(f"{args.module} is not a checked-out module.")
    info = plan(args.module)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        write_notes(info, args.out)
        if args.bundle:
            package(info, args.bundle, args.out)
    print(json.dumps(info, indent=2))
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as stream:
            for key in ("version", "tag", "asset", "title"):
                stream.write(f"{key}={info[key]}\n")
            stream.write(f"needed={str(info['needed']).lower()}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
