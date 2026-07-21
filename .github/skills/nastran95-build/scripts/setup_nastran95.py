#!/usr/bin/env python3
"""
NASTRAN-95 项目初始化脚本
==========================
从 GitHub 下载 NASTRAN-95 源码到 benchmarks/ 下。

Usage:
    python3 setup_nastran95.py
"""

import sys
import shutil
import urllib.request
import tarfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
NASTRAN_DIR = PROJECT_ROOT / "benchmarks" / "NASTRAN-95"

TARBALL_URL = "https://api.github.com/repos/OdonataResearchLLC/NASTRAN-95/tarball/develop"


def _flatten(d: Path) -> None:
    """If *d* contains exactly one subdirectory, move its contents up."""
    items = list(d.iterdir())
    if len(items) == 1 and items[0].is_dir():
        tmp = d / "_tmp"
        items[0].rename(tmp)
        for p in tmp.iterdir():
            shutil.move(str(p), str(d / p.name))
        tmp.rmdir()


def setup() -> bool:
    if NASTRAN_DIR.exists() and any(NASTRAN_DIR.iterdir()):
        print(f"  ✅ {NASTRAN_DIR} 已存在，跳过")
        return True

    NASTRAN_DIR.mkdir(parents=True, exist_ok=True)
    tar_path = PROJECT_ROOT / "/tmp/nastran95.tar.gz"

    print(f"  下载 NASTRAN-95 (develop branch) ...")
    try:
        urllib.request.urlretrieve(TARBALL_URL, tar_path)
    except Exception as e:
        print(f"  ❌ 下载失败: {e}")
        return False

    print(f"  解压 ...")
    try:
        with tarfile.open(tar_path) as tar:
            tar.extractall(NASTRAN_DIR)
    except Exception as e:
        print(f"  ❌ 解压失败: {e}")
        tar_path.unlink()
        return False

    tar_path.unlink()
    _flatten(NASTRAN_DIR)

    print(f"  ✅ NASTRAN-95 就绪 ({len(list(NASTRAN_DIR.rglob('*')))} items)")
    return True


if __name__ == "__main__":
    sys.exit(0 if setup() else 1)
