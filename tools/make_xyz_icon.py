"""Render the XYZ Control icon (SVG source -> 1024 px PNG and multi-size ICO).

Usage: python tools/make_xyz_icon.py
Writes RapidPy/xyz_control/assets/xyz_control_icon.{svg,png,ico}.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

from PySide6 import QtCore, QtGui, QtSvg

ASSETS = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "RapidPy" / "xyz_control" / "assets"
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def _holes() -> str:
    out = []
    for cx, cy in ((265, 470), (420, 470), (575, 470),
                   (310, 620), (530, 620),
                   (265, 770), (575, 770)):
        out.append(f'<circle cx="{cx}" cy="{cy}" r="38" fill="#2E2E30"/>'
                   f'<circle cx="{cx - 11}" cy="{cy - 11}" r="11" fill="#77777B"/>')
    return "".join(out)


SVG = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" width="1024" height="1024">
  <defs>
    <linearGradient id="tile" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#173A60"/>
      <stop offset="0.55" stop-color="#2A2A4E"/>
      <stop offset="1" stop-color="#5A1224"/>
    </linearGradient>
    <linearGradient id="tray" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#FBF4E8"/>
      <stop offset="1" stop-color="#E9DFD2"/>
    </linearGradient>
  </defs>
  <rect x="0" y="0" width="1024" height="1024" rx="210" fill="url(#tile)"/>
  <text x="512" y="252" text-anchor="middle" font-family="Segoe UI, Arial, sans-serif"
        font-weight="900" font-size="210" letter-spacing="6" fill="#F3EADB">XYZ</text>
  <!-- sample tray (XY) -->
  <rect x="140" y="320" width="560" height="590" rx="62" fill="#070707"/>
  <rect x="170" y="350" width="500" height="530" rx="40" fill="url(#tray)"/>
  {_holes()}
  <circle cx="420" cy="620" r="44" fill="#6B4A33"/>
  <circle cx="420" cy="620" r="31" fill="#271B16"/>
  <!-- selected hole -->
  <circle cx="420" cy="770" r="62" fill="none" stroke="#FFB347" stroke-width="22"/>
  <circle cx="420" cy="770" r="36" fill="#2E2E30"/>
  <rect x="412" y="742" width="16" height="56" fill="#7A0F1F"/>
  <rect x="392" y="762" width="56" height="16" fill="#7A0F1F"/>
  <!-- Z: rod travel arrow -->
  <rect x="822" y="420" width="34" height="390" rx="17" fill="#FFB347"/>
  <path d="M839 312 L912 440 L766 440 Z" fill="#FFB347"/>
  <path d="M839 918 L912 790 L766 790 Z" fill="#FFB347"/>
</svg>
"""


def render(size: int) -> QtGui.QImage:
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(SVG.encode()))
    image = QtGui.QImage(size, size, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
    renderer.render(painter)
    painter.end()
    return image


def png_bytes(image: QtGui.QImage) -> bytes:
    data = QtCore.QByteArray()
    buffer = QtCore.QBuffer(data)
    buffer.open(QtCore.QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    buffer.close()
    return bytes(data)


def write_ico(path: Path, sizes=SIZES) -> None:
    """ICO container with PNG-compressed entries (supported since Windows Vista)."""
    images = [png_bytes(render(size)) for size in sizes]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries, payload = b"", b""
    for size, blob in zip(sizes, images):
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(blob), offset + len(payload))
        payload += blob
    path.write_bytes(header + entries + payload)


def main() -> int:
    app = QtGui.QGuiApplication.instance() or QtGui.QGuiApplication(sys.argv[:1])
    ASSETS.mkdir(parents=True, exist_ok=True)
    (ASSETS / "xyz_control_icon.svg").write_text(SVG, encoding="utf-8")
    render(1024).save(str(ASSETS / "xyz_control_icon.png"), "PNG")
    write_ico(ASSETS / "xyz_control_icon.ico")
    del app
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
