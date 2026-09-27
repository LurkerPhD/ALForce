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


def _materialize_generated_headers() -> None:
    """Write the headers MYSTRAN's CMake generates at CONFIGURE time.

    These are not sources the corpus ships, and they are not build products
    either: they exist only because MYSTRAN's own CMakeLists configures its
    bundled third-party libraries.  The flat build deepf2c generates does not
    run those steps -- it compiles the same sources with the same include
    paths -- so the directories it is told to include are never created and
    the build dies on the first #include that needed one.  Measured from a
    wiped tree: `fatal error: metis.h` (2 sources include it), then
    `fatal error: superlu_config.h` (18 sources) once metis.h was placed.

    Both are deterministic, so they are REproduced here from the corpus's own
    files rather than remembered:

    * ``superlu_config.h`` from ``superlu_config.h.in`` -- CMake's
      ``#cmakedefine NAME @NAME@`` means "define NAME when @NAME@ is truthy,
      otherwise comment it out".  METIS is on for SuperLU
      (``TPL_ENABLE_METISLIB`` defaults ON), COLAMD and 64-bit indexing are
      off.
    * ``Binaries/METIS/include/metis.h`` -- METIS's public header with the
      two width macros PREPENDED, which is what
      ``submodules/metis_patches/CMakeLists.txt`` writes.  The shipped header
      has them commented out (``//#define IDXTYPEWIDTH 32``), and its
      ``#if IDXTYPEWIDTH == 32`` then evaluates an undefined macro as 0 and
      hits ``#error``.  IDX64 defaults OFF and REAL64 defaults ON in that
      patch file, so 32 and 64.

    Written into the SOURCE tree, like the NASTRAN-95 setup patches: the
    submodules tree is what the config's `overlay` copies into the build, so
    putting it here is what makes it reach every build.  For the METIS header
    that requires `Binaries` to be overlaid too (see `f2c_mystran.json`).

    Idempotent, and it never overwrites a file the build itself produced.
    """
    written = []

    # superlu_config.h — from its own template.
    superlu_src = MYSTRAN_DIR / "submodules" / "superlu" / "SRC"
    templ = superlu_src / "superlu_config.h.in"
    target = superlu_src / "superlu_config.h"
    if templ.is_file() and not target.is_file():
        values = {"HAVE_METIS": "TRUE"}
        out = []
        for line in templ.read_text(encoding="utf-8", errors="replace").splitlines(True):
            stripped = line.strip()
            if stripped.startswith("#cmakedefine "):
                name = stripped.split()[1]
                value = values.get(name)
                out.append(f"#define {name} {value}\n" if value
                           else f"/* #undef {name} */\n")
            else:
                out.append(line)
        target.write_text("".join(out), encoding="utf-8")
        written.append(target)

    # Binaries/METIS/include/metis.h — the public header + the width macros.
    metis_src = MYSTRAN_DIR / "submodules" / "metis" / "include" / "metis.h"
    metis_dst = MYSTRAN_DIR / "Binaries" / "METIS" / "include" / "metis.h"
    if metis_src.is_file() and not metis_dst.is_file():
        metis_dst.parent.mkdir(parents=True, exist_ok=True)
        metis_dst.write_text(
            "#define IDXTYPEWIDTH 32\n#define REALTYPEWIDTH 64\n"
            + metis_src.read_text(encoding="utf-8", errors="replace"),
            encoding="utf-8")
        written.append(metis_dst)

    for p in written:
        print(f"  🔧 已生成配置期头文件: {p.relative_to(MYSTRAN_DIR)}")
    if not written:
        print("  ℹ 配置期头文件已就绪")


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

    # ── Step 3: the headers MYSTRAN's CMake would generate ──
    # Runs on every setup(), including when the tree was already present:
    # these are the files a wiped build tree is missing, and "the tree
    # exists" is not the same as "the tree is complete".
    _materialize_generated_headers()

    return True


if __name__ == "__main__":
    sys.exit(0 if setup() else 1)
