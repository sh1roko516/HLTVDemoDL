"""生成应用图标：从 hltv.org 抓取官方 logo，生成多尺寸 .ico 与 .png。

用法：
    uv run python scripts/make_icon.py            # 从 hltv.org 抓取 256x256 logo
    uv run python scripts/make_icon.py 本地图.png   # 用本地图片生成

产物：
    src/hltv_demo_dl/assets/hltv.ico  （16/32/48/64/128/256 多尺寸，PNG 压缩条目）
    src/hltv_demo_dl/assets/hltv.png  （256x256 原图）
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

SRC_URL = "https://www.hltv.org/img/static/favicon/android-chrome-256x256.png"
SIZES = [16, 32, 48, 64, 128, 256]
ASSETS = (
    Path(__file__).resolve().parent.parent / "src" / "hltv_demo_dl" / "assets"
)


def _png_bytes(img: QImage) -> bytes:
    """把 QImage 编码为 PNG 字节。"""
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(ba)


def _make_ico(images: dict[int, bytes]) -> bytes:
    """把各尺寸 PNG 打包进 ICO 容器（PNG 压缩条目，Vista 起支持）。"""
    count = len(images)
    header = struct.pack("<HHH", 0, 1, count)  # ICONDIR
    entries: list[bytes] = []
    data = b""
    offset = 6 + 16 * count
    for size in sorted(images):
        blob = images[size]
        dim = 0 if size >= 256 else size  # 256 用 0 表示
        entries.append(
            struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(blob), offset)
        )
        data += blob
        offset += len(blob)
    return header + b"".join(entries) + data


def main() -> int:
    app = QApplication([])  # 仅用于 QImage

    src = sys.argv[1] if len(sys.argv) > 1 else ""
    if src:
        img = QImage(src)
    else:
        # 从 hltv.org 抓取（curl_cffi 模拟浏览器指纹，避免被拦）
        from curl_cffi import requests as cr

        r = cr.get(SRC_URL, impersonate="chrome", timeout=30)
        r.raise_for_status()
        img = QImage()
        img.loadFromData(r.content)
    if img.isNull():
        print("无法加载图标图片", file=sys.stderr)
        return 1

    images: dict[int, bytes] = {}
    for size in SIZES:
        scaled = img.scaled(
            size, size, Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        images[size] = _png_bytes(scaled)

    ASSETS.mkdir(parents=True, exist_ok=True)
    (ASSETS / "hltv.png").write_bytes(images[256])
    (ASSETS / "hltv.ico").write_bytes(_make_ico(images))
    print(f"已生成: {ASSETS / 'hltv.ico'} 与 {ASSETS / 'hltv.png'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
