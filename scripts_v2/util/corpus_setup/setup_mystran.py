#!/usr/bin/env python3
"""
MYSTRAN 项目初始化脚本
========================
从 GitHub 下载 MYSTRAN 源码和验证套件到 benchmarks/ 下。

Usage:
    python3 setup_mystran.py
"""

import subprocess
import sys
import shutil
import urllib.request
import tarfile
from pathlib import Path

# 4 levels: scripts_v2/util/corpus_setup/<this file> -> the checkout root.
PROJECT_ROOT = Path(__file__).resolve().parents[3]
MYSTRAN_DIR = PROJECT_ROOT / "benchmarks" / "MYSTRAN"
VALIDATION_DIR = PROJECT_ROOT / "benchmarks" / "MYSTRAN_Validation"

SOURCES = [
    ("MYSTRAN", "MYSTRANsolver", "MYSTRANSolver", "main",
     "https://api.github.com/repos/MYSTRANsolver/MYSTRANSolver/tarball/main"),
    ("MYSTRAN_Validation", "MYSTRANsolver", "MYSTRAN_Validation", "main",
     "https://api.github.com/repos/MYSTRANsolver/MYSTRAN_Validation/tarball/main"),
]

SUBMODULE_URLS = {
    "superlu":  ("xiaoyeli/superlu",  "https://api.github.com/repos/xiaoyeli/superlu/tarball/master"),
    "metis":    ("KarypisLab/METIS",   "https://api.github.com/repos/KarypisLab/METIS/tarball/master"),
    "GKlib":    ("KarypisLab/GKlib",   "https://api.github.com/repos/KarypisLab/GKlib/tarball/master"),
    "lapack":   ("Reference-LAPACK/lapack", "https://api.github.com/repos/Reference-LAPACK/lapack/tarball/master"),
}


def _flatten(d: Path) -> None:
    """If *d* contains exactly one subdirectory, move its contents up."""
    items = list(d.iterdir())
    if len(items) == 1 and items[0].is_dir():
        tmp = d / "_tmp"
        items[0].rename(tmp)
        for p in tmp.iterdir():
            shutil.move(str(p), str(d / p.name))
        tmp.rmdir()


def _download_and_extract(url: str, dest_dir: Path) -> bool:
    """Download tarball from URL and extract into dest_dir."""
    tar_path = dest_dir.parent / f"_{dest_dir.name}.tar.gz"
    print(f"  下载 {url.split('/')[-1]} ...")
    try:
        urllib.request.urlretrieve(url, tar_path)
    except Exception as e:
        print(f"  ❌ 下载失败: {e}")
        return False
    try:
        with tarfile.open(tar_path) as tar:
            tar.extractall(dest_dir)
    except Exception as e:
        print(f"  ❌ 解压失败: {e}")
        tar_path.unlink()
        return False
    tar_path.unlink()
    _flatten(dest_dir)
    return True


def setup() -> bool:
    """Setup MYSTRAN benchmark environment."""

    # ── Step 1: MYSTRAN 源码 ──
    if MYSTRAN_DIR.exists() and any(MYSTRAN_DIR.iterdir()):
        print(f"  ✅ {MYSTRAN_DIR} 已存在，跳过")
    else:
        MYSTRAN_DIR.mkdir(parents=True, exist_ok=True)
        if not _download_and_extract(SOURCES[0][4], MYSTRAN_DIR):
            return False
        print("  ✅ MYSTRAN 源码就绪")

    # ── Step 1b: 子模块（SuperLU, METIS, LAPACK）──
    submod_dir = MYSTRAN_DIR / "submodules"
    submod_dir.mkdir(parents=True, exist_ok=True)
    for name, (owner_repo, url) in SUBMODULE_URLS.items():
        target = submod_dir / name
        if target.exists() and any(target.iterdir()):
            print(f"  ✅ submodule {name} 已存在，跳过")
            continue
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)
        if not _download_and_extract(url, target):
            print(f"  ⚠ submodule {name} 下载失败")
            continue
    print("  ✅ 子模块就绪")

    # ── Step 2: MYSTRAN_Validation ──
    if VALIDATION_DIR.exists() and any(VALIDATION_DIR.iterdir()):
        print(f"  ✅ {VALIDATION_DIR} 已存在，跳过")
    else:
        VALIDATION_DIR.mkdir(parents=True, exist_ok=True)
        if not _download_and_extract(SOURCES[1][4], VALIDATION_DIR):
            return False
        print("  ✅ MYSTRAN_Validation 就绪")

    return True


if __name__ == "__main__":
    sys.exit(0 if setup() else 1)
