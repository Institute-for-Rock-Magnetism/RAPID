"""Render every RapidPy app icon from its SVG source.

Usage: python tools/make_app_icons.py [module ...]

Each module keeps its artwork as ``assets/<icon>.svg``. This writes the
1024 px PNG and the multi-size ICO beside it, and a cropped SVG in
``docs/site/images/app-icons`` for the website. Edit the SVG, run this, then
rebuild the apps.

Qt's SVG renderer skips the clip paths and drop shadows the artwork uses, so
the drawing is done by Microsoft Edge (or Chrome) in headless mode.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
RAPIDPY = ROOT / "RapidPy"
SITE_ICONS = ROOT / "docs" / "site" / "images" / "app-icons"
sys.path.insert(0, str(RAPIDPY))

from PySide6 import QtCore, QtGui  # noqa: E402

from rapidpy_common.app_icon import write_ico  # noqa: E402

#: module -> icon file stem. The stems are also the taskbar identities, so they stay.
ICONS = {
    "rapid_main": "rapid_main_icon",
    "adwin_comms": "adwin_icon",
    "af_clip_test": "af_clip_test_icon",
    "af_tuner": "af_tuner_icon",
    "com_port_mapper": "com_port_mapper_icon",
    "data_viewer": "data_viewer_icon",
    "dc_motor_control": "dc_motor_control_icon",
    "gaussmeter_control": "gaussmeter_icon",
    "manual_measurement_harness": "manual_measurement_harness_icon",
    "sample_prep_queue_builder": "sample_prep_queue_builder_icon",
    "settings_editor": "settings_editor_icon",
    "susceptibility_meter": "susceptibility_meter",
    "system_shell": "system_shell_icon",
    "usb234_output_test": "usb234_output_test",
    "vrm_logger": "vrm_icon",
    "webcam_viewer": "webcam_viewer_icon",
    "xyz_control": "xyz_control_icon",
}
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
PNG_SIZE = 1024
#: The artwork is a 464-unit tile inside a 512-unit canvas. Windows icons run to
#: the edge, so the margin is cropped and the drawing uses every pixel it has.
TILE_VIEWBOX = "24 24 464 464"
#: Up to 24 px the drawing (not the tile) is enlarged so its lines stay visible.
SMALL_SIZES, SMALL_ZOOM = (16, 20, 24), 1.22
TILE = re.compile(r'(<!-- Base Tile -->\s*<rect [^>]*/>)(.*)(<!-- Thin Tile Border -->)', re.DOTALL)


def find_browser() -> str:
    for base in ("ProgramFiles(x86)", "ProgramFiles", "LocalAppData"):
        for name in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
            candidate = Path(os.environ.get(base, "")) / name
            if candidate.is_file():
                return str(candidate)
    found = shutil.which("msedge") or shutil.which("google-chrome") or shutil.which("chromium")
    if not found:
        raise SystemExit("Microsoft Edge or Chrome is needed to draw the icons.")
    return found


def render(browser: str, svg: Path, work: Path, zoom: float = 1.0) -> QtGui.QImage:
    """The cropped tile at 2048 px with a transparent background."""
    side = PNG_SIZE * 2
    source = svg.read_text(encoding="utf-8")
    if 'viewBox="0 0 512 512"' not in source:
        raise SystemExit(f"{svg}: expected viewBox 0 0 512 512")
    source = source.replace('viewBox="0 0 512 512"', f'viewBox="{TILE_VIEWBOX}" width="{side}" height="{side}"', 1)
    if zoom != 1.0:
        shift = 256 * (1 - zoom)
        source, found = TILE.subn(
            rf'\1<g transform="translate({shift} {shift}) scale({zoom})">\2</g>\3', source)
        if found != 1:
            raise SystemExit(f"{svg}: could not find the tile and its border")
    page, shot = work / f"{svg.stem}.html", work / f"{svg.stem}.png"
    page.write_text(f"<!doctype html><meta charset=utf-8><style>*{{margin:0}}svg{{display:block}}</style>{source}",
                    encoding="utf-8")
    subprocess.run(
        [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--force-device-scale-factor=1",
         "--default-background-color=00000000", f"--user-data-dir={work / 'profile'}",
         f"--window-size={side},{side + 200}", f"--screenshot={shot}", page.as_uri()],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120,
    )
    image = QtGui.QImage(str(shot))
    if image.isNull():
        raise SystemExit(f"{svg}: the browser produced no image")
    image = image.copy(0, 0, side, side).convertToFormat(QtGui.QImage.Format.Format_ARGB32)
    if image.pixelColor(0, 0).alpha() or not image.pixelColor(side // 2, side - 40).alpha():
        raise SystemExit(f"{svg}: the render is not a tile on a transparent background")
    return image


def scaled(image: QtGui.QImage, size: int) -> QtGui.QImage:
    """Halve repeatedly before the last step, so small frames average every source pixel."""
    mode = (QtCore.Qt.AspectRatioMode.IgnoreAspectRatio, QtCore.Qt.TransformationMode.SmoothTransformation)
    while image.width() >= size * 2:
        image = image.scaled(image.width() // 2, image.height() // 2, *mode)
    return image if image.width() == size else image.scaled(size, size, *mode)


def main(modules: list[str]) -> int:
    unknown = sorted(set(modules) - set(ICONS))
    if unknown:
        raise SystemExit(f"Unknown module: {', '.join(unknown)}")
    app = QtGui.QGuiApplication.instance() or QtGui.QGuiApplication(sys.argv[:1])
    browser = find_browser()
    SITE_ICONS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        for module in modules or ICONS:
            assets, stem = RAPIDPY / module / "assets", ICONS[module]
            svg = assets / f"{stem}.svg"
            image = render(browser, svg, Path(folder))
            small = render(browser, svg, Path(folder), SMALL_ZOOM)
            png, ico = assets / f"{stem}.png", assets / f"{stem}.ico"
            if not scaled(image, PNG_SIZE).save(str(png), "PNG"):
                raise SystemExit(f"Could not write {png}")
            write_ico({size: scaled(small if size in SMALL_SIZES else image, size) for size in SIZES}, ico)
            if module == "rapid_main":
                # The window icon and the old fallback name show the same artwork.
                for name in ("rapid_main_window_icon", "rapid_icon"):
                    shutil.copyfile(png, assets / f"{name}.png")
                    shutil.copyfile(ico, assets / f"{name}.ico")
            (SITE_ICONS / f"{module.replace('_', '-')}.svg").write_text(
                svg.read_text(encoding="utf-8").replace('viewBox="0 0 512 512"', f'viewBox="{TILE_VIEWBOX}"', 1),
                encoding="utf-8", newline="\n")
            print(f"{module}: {svg.name} -> {png.name}, {ico.name}")
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
