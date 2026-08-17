"""归档文件解压：支持 .rar / .zip / .gz / .bz2 / .xz 等常见格式。

设计：
- .zip / .gz / .bz2 / .xz 用 Python 标准库即可；
- .rar 需要外部工具：优先 rarfile（若安装了且能找到 unrar/bsdtar/7z
  等工具），否则依次尝试 7z / unrar / bsdtar / tar（Windows 11 自带
  tar.exe 即 bsdtar，可解 rar）。
- 解压失败抛出 ArchiveError，由调用方记录到任务状态。
"""

from __future__ import annotations

import bz2
import gzip
import lzma
import shutil
import subprocess
import zipfile
from pathlib import Path


class ArchiveError(Exception):
    """解压失败。"""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _sibling_name(path: Path, new_suffix: str) -> Path:
    """生成同目录下的姊妹文件（去掉全部旧后缀，换上新后缀）。"""
    name = path.name
    stem = name.partition(".")[0] if "." in name else name
    return path.with_name(stem + new_suffix)


def _run_tool(tool: str, args: list[str], workdir: Path) -> None:
    """运行外部解压工具；失败抛 ArchiveError。"""
    try:
        proc = subprocess.run(
            [tool, *args],
            cwd=str(workdir),
            capture_output=True,
            timeout=600,
        )
    except FileNotFoundError as exc:
        raise ArchiveError(f"未找到解压工具：{tool}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ArchiveError(f"解压超时：{tool}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or b"").decode("utf-8", "replace")
        raise ArchiveError(f"解压工具 {tool} 失败：{detail.strip()[:200]}")


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def extract_archive(path: Path) -> list[Path]:
    """解压归档文件到其所在目录，返回解压出的文件列表。

    支持的格式：.zip / .rar / .gz / .bz2 / .xz；纯 .dem 文件无需解压。
    """
    path = Path(path)
    if not path.exists():
        raise ArchiveError(f"文件不存在：{path}")
    suffix = path.suffix.lower()
    out_dir = path.parent

    if suffix == ".zip":
        return _extract_zip(path)
    if suffix == ".rar":
        return _extract_rar(path)
    if suffix in (".gz", ".bz2", ".xz"):
        return _extract_single_stream(path, suffix)
    if suffix == ".dem":
        return [path]  # 本身就是 demo 文件
    # 未知格式：不报错，当作无需解压
    return [path]


def _extract_zip(path: Path) -> list[Path]:
    """用标准库解压 .zip。"""
    try:
        with zipfile.ZipFile(path) as zf:
            zf.extractall(path.parent)
            return [path.parent / n for n in zf.namelist() if not n.endswith("/")]
    except zipfile.BadZipFile as exc:
        raise ArchiveError(f"不是有效的 zip 文件：{exc}") from exc


def _extract_single_stream(path: Path, suffix: str) -> list[Path]:
    """解压 .gz / .bz2 / .xz 单流压缩（如 .dem.gz -> .dem）。"""
    target = _sibling_name(path, ".dem")
    try:
        if suffix == ".gz":
            with gzip.open(path, "rb") as fin, target.open("wb") as fout:
                shutil.copyfileobj(fin, fout)
        elif suffix == ".bz2":
            with bz2.open(path, "rb") as fin, target.open("wb") as fout:
                shutil.copyfileobj(fin, fout)
        else:
            with lzma.open(path, "rb") as fin, target.open("wb") as fout:
                shutil.copyfileobj(fin, fout)
    except (OSError, EOFError, lzma.LZMAError) as exc:
        raise ArchiveError(f"解压 {path.name} 失败：{exc}") from exc
    return [target]


def _extract_rar(path: Path) -> list[Path]:
    """解压 .rar：调用外部工具（7-Zip / WinRAR / bsdtar，Windows 自带 tar.exe）。

    按工具名选择参数：
    - 7z / 7za / 7zr：`x -y -o<目录> <文件>`
    - unrar / winrar：`x -y <文件> <目录>`
    - bsdtar / tar（Windows 11 自带，可解 rar）：`-xf <文件>`
    """
    tool = _find_tool()
    if tool is None:
        raise ArchiveError(
            f"解压 {path.name} 需要 rar 工具，请安装 7-Zip 或 WinRAR，"
            "并确保其可执行文件在 PATH 中"
        )
    tool_name = Path(tool).name.lower()
    if "7z" in tool_name:
        args = ["x", "-y", f"-o{path.parent}", str(path)]
    elif "unrar" in tool_name or "winrar" in tool_name:
        args = ["x", "-y", str(path)]  # 在归档所在目录（cwd）执行
    else:  # bsdtar / tar（Windows 11 自带，可解 rar）
        args = ["-xf", str(path)]
    _run_tool(tool, args, path.parent)
    return [p for p in path.parent.iterdir() if p.is_file() and p != path]


def _find_tool() -> str | None:
    """在 PATH 中查找可用的 rar 解压工具。"""
    for name in ("7z", "7za", "7zr", "unrar", "bsdtar", "tar"):
        found = shutil.which(name)
        if found:
            return found
    return None
