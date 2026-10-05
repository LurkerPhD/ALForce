#!/usr/bin/env python3
"""
LAPACK 项目初始化脚本 — alforce benchmark corpus
=================================================
Downloads Reference-LAPACK into benchmarks/lapack/ if it is not already there.

Usage:
    python3 setup_lapack.py

Idempotent: an existing non-empty benchmarks/lapack/ is left untouched, so this
is safe to re-run before every build.
"""

import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

# 4 levels: scripts_v2/util/corpus_setup/<this file> -> the checkout root.
PROJECT_ROOT = Path(__file__).resolve().parents[3]
LAPACK_DIR = PROJECT_ROOT / "benchmarks" / "lapack"

# Pinned to the release tag rather than `master`: this corpus is a *baseline*,
# and an unpinned corpus would silently change what "the benchmark passes"
# means between runs.  Reference-LAPACK tags releases as `v3.12.0` etc.
LAPACK_REPO = "Reference-LAPACK/lapack"
LAPACK_REF = "v3.12.0"
LAPACK_TARBALL = (f"https://api.github.com/repos/{LAPACK_REPO}"
                  f"/tarball/{LAPACK_REF}")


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
    tar_path = dest_dir.parent / f"_{dest_dir.name}.tar.gz"
    print(f"  下载 {url} ...")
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


def _git_clone_fallback(dest_dir: Path) -> bool:
    """Fall back to a shallow clone if the tarball API is unavailable."""
    print(f"  tarball 不可用，改用 git clone {LAPACK_REF} ...")
    try:
        subprocess.run(
            ["git", "clone", "--depth", "1", "--branch", LAPACK_REF,
             f"https://github.com/{LAPACK_REPO}.git", str(dest_dir)],
            check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as e:
        print(f"  ❌ clone 失败: {e.stderr[:400]}")
        return False
    shutil.rmtree(dest_dir / ".git", ignore_errors=True)
    return True


def setup() -> bool:
    if LAPACK_DIR.exists() and any(LAPACK_DIR.iterdir()):
        print(f"  ✅ {LAPACK_DIR} 已存在，跳过")
        return True

    LAPACK_DIR.mkdir(parents=True, exist_ok=True)
    ok = _download_and_extract(LAPACK_TARBALL, LAPACK_DIR)
    if not ok:
        # Clear the partial extract before retrying a different transport.
        for p in LAPACK_DIR.iterdir():
            shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink()
        ok = _git_clone_fallback(LAPACK_DIR)

    if not ok:
        print("  ❌ LAPACK 源码获取失败")
        return False

    n = sum(1 for _ in (LAPACK_DIR / "SRC").glob("*")) if (
        LAPACK_DIR / "SRC").is_dir() else 0
    print(f"  ✅ LAPACK {LAPACK_REF} 就绪 (SRC/ 下 {n} 项)")
    return True


if __name__ == "__main__":
    sys.exit(0 if setup() else 1)
