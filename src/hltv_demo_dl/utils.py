"""通用工具函数：文件名清洗、人类可读大小等。"""

from __future__ import annotations

import re
from pathlib import Path

# Windows 文件名中不允许出现的字符（Linux/macOS 上同样保守处理）
_ILLEGAL_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# 连续空白与首尾空白
_WHITESPACE = re.compile(r"\s+")
# 常见的尾部点号/空格问题
_TRAILING_DOTS = re.compile(r"[. ]+$")


def sanitize_filename(name: str, max_len: int = 80) -> str:
    """把任意字符串清洗为安全的文件名。

    - 替换 Windows 非法字符为下划线
    - 压缩连续空白
    - 去掉首尾空白与点号（避免 Windows 保留名/结尾点问题）
    - 超长截断并保留扩展名（如有）
    """
    if not name:
        return "unnamed"
    name = _ILLEGAL_CHARS.sub("_", name)
    name = _WHITESPACE.sub(" ", name).strip()
    name = _TRAILING_DOTS.sub("", name)

    # 若带扩展名，截断时保留扩展名，保证文件类型不变
    if "." in name:
        stem, _, ext = name.rpartition(".")
        if len(ext) <= 10 and ext:
            stem = stem[: max_len - len(ext) - 1]
            name = f"{stem}.{ext}"
        else:
            name = name[:max_len]
    else:
        name = name[:max_len]
    return name.strip(". ") or "unnamed"


def human_size(num: float | int | None) -> str:
    """把字节数格式化为人类可读字符串，如 1.2 MB。"""
    if num is None or num < 0:
        return "-"
    size = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024
    return f"{size:.1f} TB"


def format_speed(bytes_per_sec: float | None) -> str:
    """把下载速度（字节/秒）格式化为可读字符串。"""
    if bytes_per_sec is None or bytes_per_sec < 0:
        return "-"
    return f"{human_size(bytes_per_sec)}/s"


def unique_path(path: Path) -> Path:
    """若目标文件已存在，自动追加 (2)/(3)… 后缀，避免覆盖已有文件。

    支持多段扩展名：如 demo.dem.gz 已存在，则生成 demo (2).dem.gz。
    """
    if not path.exists():
        return path
    name = path.name
    if "." in name:
        stem, _, ext = name.partition(".")
        ext = "." + ext
    else:
        stem, ext = name, ""
    for i in range(2, 1000):
        candidate = path.with_name(f"{stem} ({i}){ext}")
        if not candidate.exists():
            return candidate
    return path
