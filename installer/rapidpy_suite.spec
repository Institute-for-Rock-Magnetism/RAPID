"""One analysis of the staged wheel, one onedir runtime, one PE per launcher."""
import json
import os
from pathlib import Path
import sys
import tomllib

from PyInstaller.utils.hooks import collect_data_files, copy_metadata
from PyInstaller.utils.win32 import versioninfo as vi

root = Path(SPECPATH).parent
packages = Path(os.environ["RAPIDPY_RELEASE_PACKAGES"]).resolve(strict=True)
sys.path.insert(0, str(packages))
inventory = packages / "launchers.json"
apps = json.loads(inventory.read_text(encoding="utf-8-sig"))
project = tomllib.loads((root / "RapidPy/pyproject.toml").read_text(encoding="utf-8"))
# A module release carries the module's own version.
version = os.environ.get("RAPIDPY_APP_VERSION") or project["project"]["version"]
numbers = (*map(int, version.split(".")), 0)


def windows_version(exe, title):
    fields = {"FileDescription": title, "ProductName": "RapidPy", "ProductVersion": version,
              "FileVersion": version, "OriginalFilename": exe + ".exe", "InternalName": exe}
    strings = [vi.StringStruct(k, v) for k, v in fields.items()]
    return vi.VSVersionInfo(ffi=vi.FixedFileInfo(filevers=numbers, prodvers=numbers, fileType=1),
                            kids=[vi.StringFileInfo([vi.StringTable("040904B0", strings)]),
                                  vi.VarFileInfo([vi.VarStruct("Translation", [1033, 1200])])])


datas = [(str(inventory), "."), (str(root / "LICENSE"), "."),
         (str(root / "VB6/ADwin/sineout.T91"), "VB6/ADwin"),
         (str(root / "tools/usb5100_probe.exe"), "tools"),
         (str(root / "lib/usb5100.dll"), "tools"), (str(root / "lib/libusb0.dll"), "tools")]
datas += copy_metadata("berkeley-rapidpy")
hidden = ["pyqtgraph.exporters"]
for package in sorted(packages.iterdir()):
    if not (package / "__init__.py").exists():
        continue
    datas += collect_data_files(package.name)
    # Include lazy imports (Main tools, diagnostics and labupdate) without
    # importing the application modules on the build machine.
    hidden.extend(".".join(p.relative_to(packages).with_suffix("").parts)
                  for p in sorted(package.rglob("*.py")) if p.name != "__init__.py")
    hidden.append(package.name)

launchers = []
for module, info in sorted(apps.items()):
    if info.get("Retired"):
        continue
    assets = root / "RapidPy" / module / "assets"
    if module == "rapid_main":
        icon = assets / "rapid_main_window_icon.ico"
    else:
        icon, = assets.glob("*.ico")
    if not (packages / module / "app.py").is_file():
        raise ValueError(f"Missing wheel entry for {module}")
    if not (assets / "__init__.py").exists() or module == "vrm_logger":
        # Older nested apps use ../assets. USB and susceptibility use ./assets.
        if not (packages / module / "assets").exists():
            datas.extend((str(p), "assets") for p in assets.iterdir()
                         if p.suffix in {".ico", ".png", ".svg"})
    launchers.append((info["Exe"], info["Name"], icon, False))
    if "Console" in info:
        launchers.append((info["Console"], info["Name"] + " Console", icon, True))

# noarchive puts bytecode in _internal once. Passing the usual populated
# PYZ to every EXE embeds the entire Python application in every launcher.
a = Analysis([str(root / "installer/suite_entry.py")], pathex=[str(packages), str(root / "tools"), str(root)],
             datas=datas, hiddenimports=hidden, noarchive=True,
             runtime_hooks=[str(root / "installer/pin_runtime.py")],
             excludes=["pytest", "IPython", "notebook"])


def host_shadow(entry):
    # Avoid loading build-host Poppler ICU and private CRT shims before Qt.
    name = Path(entry[0]).name.lower()
    return name in {"icuuc.dll", "icudt78.dll", "ucrtbase.dll"} or name.startswith("api-ms-win-")


a.binaries = [entry for entry in a.binaries if not host_shadow(entry)]
pyz = PYZ(a.pure)
executables = [EXE(pyz, a.scripts, [], exclude_binaries=True, name=name, console=console,
                   icon=str(icon), version=windows_version(name, title), upx=False)
               for name, title, icon, console in launchers]
coll = COLLECT(*executables, a.binaries, a.datas, name="RapidPy", strip=False, upx=False)
