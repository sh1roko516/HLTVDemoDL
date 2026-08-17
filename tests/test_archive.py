"""归档解压模块测试：zip/gz/bz2 真实解压 + rar 工具分派（mock）。"""

from __future__ import annotations

import bz2
import gzip
import zipfile
from pathlib import Path

import pytest

from hltv_demo_dl.archive import ArchiveError, extract_archive


class TestZip:
    def test_extract_zip(self, tmp_path: Path):
        """zip 解压到归档所在目录。"""
        archive = tmp_path / "match.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("match.dem", b"demo-data")
            zf.writestr("note.txt", b"hello")
        out = extract_archive(archive)
        assert (tmp_path / "match.dem").read_bytes() == b"demo-data"
        assert (tmp_path / "note.txt").read_bytes() == b"hello"
        assert len(out) == 2

    def test_bad_zip_raises(self, tmp_path: Path):
        archive = tmp_path / "bad.zip"
        archive.write_bytes(b"not a zip")
        with pytest.raises(ArchiveError):
            extract_archive(archive)


class TestSingleStream:
    def test_extract_gz(self, tmp_path: Path):
        archive = tmp_path / "match.dem.gz"
        with gzip.open(archive, "wb") as f:
            f.write(b"demo-data")
        out = extract_archive(archive)
        assert (tmp_path / "match.dem").read_bytes() == b"demo-data"
        assert out == [tmp_path / "match.dem"]

    def test_extract_bz2(self, tmp_path: Path):
        archive = tmp_path / "match.dem.bz2"
        with bz2.open(archive, "wb") as f:
            f.write(b"demo-data")
        out = extract_archive(archive)
        assert (tmp_path / "match.dem").read_bytes() == b"demo-data"
        assert out == [tmp_path / "match.dem"]

    def test_missing_file_raises(self, tmp_path: Path):
        with pytest.raises(ArchiveError):
            extract_archive(tmp_path / "nope.zip")


class TestRarDispatch:
    def test_no_tool_raises(self, tmp_path: Path, monkeypatch):
        """没有可用 rar 工具时给出友好错误。"""
        from hltv_demo_dl import archive

        monkeypatch.setattr(archive, "_find_tool", lambda: None)
        rar_file = tmp_path / "match.rar"
        rar_file.write_bytes(b"fake rar")
        with pytest.raises(ArchiveError, match="7-Zip|WinRAR"):
            extract_archive(rar_file)

    def test_7z_style_args(self, tmp_path: Path, monkeypatch):
        """7z 工具使用 -o 参数；模拟工具成功（创建占位输出）。"""
        from hltv_demo_dl import archive

        def fake_tool(tool, args, workdir):
            assert "7z" in tool
            assert any(a.startswith("-o") for a in args)
            # 模拟解压产物
            (workdir / "match.dem").write_bytes(b"out")

        monkeypatch.setattr(archive, "_find_tool", lambda: "C:/tools/7z.exe")
        monkeypatch.setattr(archive, "_run_tool", fake_tool)
        rar_file = tmp_path / "match.rar"
        rar_file.write_bytes(b"fake rar")
        out = extract_archive(rar_file)
        assert (tmp_path / "match.dem").read_bytes() == b"out"
        assert rar_file in out or len(out) >= 1

    def test_tar_style_args(self, tmp_path: Path, monkeypatch):
        """Windows tar(bsdtar) 使用 -xf 参数。"""
        from hltv_demo_dl import archive

        captured = {}

        def fake_tool(tool, args, workdir):
            captured["args"] = args

        monkeypatch.setattr(archive, "_find_tool", lambda: "C:/Windows/System32/tar.exe")
        monkeypatch.setattr(archive, "_run_tool", fake_tool)
        rar_file = tmp_path / "match.rar"
        rar_file.write_bytes(b"fake rar")
        extract_archive(rar_file)
        assert captured["args"] == ["-xf", str(rar_file)]
