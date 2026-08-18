"""开发辅助：下载 HLTV 图标并检查尺寸。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from curl_cffi import requests as cr
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

app = QApplication([])

s = cr.Session(impersonate="chrome", timeout=30)
urls = {
    "apple-touch": "https://www.hltv.org/img/static/favicon/apple-touch-icon.png",
    "favicon32": "https://www.hltv.org/img/static/favicon/favicon-32x32.png",
    "site-logo2x": "https://www.hltv.org/img/static/TopSmallLogo2x.png",
    "manifest": "https://www.hltv.org/img/static/favicon/manifest.json",
}
for name, url in urls.items():
    r = s.get(url)
    print(name, "->", r.status_code, "| type:", r.headers.get("content-type"), "| len:", len(r.content))
    if r.status_code == 200 and len(r.content) < 5_000_000:
        out = Path(f"probe_{name}{Path(url).suffix or '.png'}")
        out.write_bytes(r.content)
        if out.suffix.lower() in (".png",):
            img = QImage(str(out))
            print("   size:", img.width(), "x", img.height())
s.close()
