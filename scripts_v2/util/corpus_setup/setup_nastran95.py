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

# 4 levels: scripts_v2/util/corpus_setup/<this file> -> the checkout root.
PROJECT_ROOT = Path(__file__).resolve().parents[3]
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


def _apply_linux_patches() -> None:
    """Apply Linux portability patches to NASTRAN-95.

    NASTRAN-95 ships hard-coded for a Windows machine type (MACH=19), which
    uses backslash path separators and cannot open its rigid-format / NASINFO
    files on Linux.  The patches below fix that:

      1. mds/btstrp.f  — replace the hard-coded path-separator logic with a
         runtime host-OS detection.  MACH stays 19 (X86_64 hardware), but the
         OS banner and the path separator are derived from the PATH
         environment variable ('/' => LINUX, '\\' => Windows) at run time.
      2. bin/nastran.nml — ``rfdircty = 'dmap\\rf'`` -> ``'dmap/rf'``.
      3. dmap/rf/NASINFO — ``TIM =    -99`` -> ``TIM =     16``, which makes
         NASTRAN USE the 16 GINO timing constants already listed on the two
         lines below it instead of computing them.

    Patch 3 is not portability but REPRODUCIBILITY.  NASTRAN measures those
    constants at run time with CPUTIM (subroutine TMTSIO) whenever TIM is not
    16, and they feed TIMEEQ's cost model for the candidate bandwidths that
    GENVEC picks between.  Measured values drift with machine load, so on a
    near-tie the choice flips: the same reference binary run 10 times on
    D10-01-1A chose BBAR=4 six times and BBAR=5 four times, and a different
    bandwidth reorders the pivot sequence, which changes the EIGENVECTORS
    (the eigenvalues themselves matched either way).  With TIM = 16 the
    computation is skipped by construction (TMTSIO returns immediately) and
    the same run chose BBAR=5 ten times out of ten.

    The NASINFO file's own section 2 documents exactly this switch:
    "IF THESE CONSTANTS ARE ALREADY AVAILABLE TO NASTRAN, THE TIMING
    COMPUTATIONS ARE SKIPPED, THUS SAVING CPU TIME IN ALL NASTRAN JOBS."
    The values shipped in the file are the ones the corpus lists for this
    machine class; they are not invented here.

    The reference and the generated C++ both read this one file (staging
    symlinks ``{home}/dmap`` to ``benchmarks/NASTRAN-95/dmap`` and
    ``rfdircty`` is ``dmap/rf``), so pinning it pins both sides — the
    comparison stays honest.
    """
    patches = [
        (NASTRAN_DIR / "source" / "mds" / "btstrp.f",
         [
             ("      character*1 pthsep\n      common /pthblk/ pthsep\nC\n",
              "      character*1 pthsep\n      common /pthblk/ pthsep\nC\n"
              "      character*512 envv\n      integer lenvv, ii\nC\n"),
             ("  100 MACH = 19\n"
              "      MCHNAM = COMPUT(MACH)\n"
              "      MACHOS = COMPOS(MACH)\n"
              "      SYSBUF = MCONST(MACH)\n"
              "      IBMCDC = 1\n"
              "      IF (MACH.EQ.2 .OR. MACH.EQ.4) IBMCDC = 0\n"
              "C\n"
              "      if (mach.EQ.19) then\n"
              "         pthsep = char(92)      ! \\\n"
              "      else\n"
              "         pthsep = char(47)      ! /\n"
              "      end if\n",
              "  100 MACH = 19\n"
              "      MCHNAM = COMPUT(MACH)\n"
              "      MACHOS = COMPOS(MACH)\n"
              "      SYSBUF = MCONST(MACH)\n"
              "      IBMCDC = 1\n"
              "      IF (MACH.EQ.2 .OR. MACH.EQ.4) IBMCDC = 0\n"
              "C\n"
              "C     Detect the host OS at runtime instead of hard-coding a\n"
              "C     machine type: PATH uses '/' on Unix and '\\' on Windows.\n"
              "C     Set the path separator and OS banner to match the real\n"
              "C     system.\n"
              "      MACHOS = 'Windows_NT  '\n"
              "      pthsep = char(92)      ! \\\n"
              "      CALL GET_ENVIRONMENT_VARIABLE('PATH', ENVV, LENVV)\n"
              "      DO II = 1, LENVV\n"
              "        IF (ENVV(II:II) .EQ. '/') THEN\n"
              "          MACHOS = 'LINUX       '\n"
              "          pthsep = char(47)      ! /\n"
              "        END IF\n"
              "      END DO\n"),
         ]),
        (NASTRAN_DIR / "bin" / "nastran.nml",
         [("rfdircty = 'dmap\\rf'", "rfdircty = 'dmap/rf'")]),
        (NASTRAN_DIR / "dmap" / "rf" / "NASINFO",
         [("TIM =    -99", "TIM =     16")]),
    ]
    for path, replacements in patches:
        if not path.exists():
            print(f"  ⚠ 补丁目标不存在: {path}")
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        changed = False
        for old, new in replacements:
            # `new in text` FIRST, then `old in text`.  Testing `old` alone
            # is not idempotent when the patch text CONTAINS the anchor it
            # replaced -- btstrp.f's does, because the marker line is kept --
            # so a second run would append the block again (measured: three
            # copies of the declaration after three runs).
            if new in text:
                continue
            if old in text:
                text = text.replace(old, new)
                changed = True
            else:
                print(f"  ⚠ 未找到待替换文本: {path.name}")
        if changed:
            path.write_text(text, encoding="utf-8")
            print(f"  🔧 已打补丁: {path.name}")
        else:
            print(f"  ℹ 已打过补丁: {path.name}")


def setup() -> bool:
    if NASTRAN_DIR.exists() and any(NASTRAN_DIR.iterdir()):
        print(f"  ✅ {NASTRAN_DIR} 已存在，跳过下载")
        # The patches are idempotent, so they run on an ALREADY-SET-UP tree
        # too.  Skipping them here meant a patch added later never reached a
        # checkout that had been prepared once — the tree looks ready, so
        # nothing ever applies it again.
        _apply_linux_patches()
        return True

    NASTRAN_DIR.mkdir(parents=True, exist_ok=True)
    tar_path = PROJECT_ROOT / "/tmp/nastran95.tar.gz"

    print("  下载 NASTRAN-95 (develop branch) ...")
    try:
        urllib.request.urlretrieve(TARBALL_URL, tar_path)
    except Exception as e:
        print(f"  ❌ 下载失败: {e}")
        return False

    print("  解压 ...")
    try:
        with tarfile.open(tar_path) as tar:
            tar.extractall(NASTRAN_DIR)
    except Exception as e:
        print(f"  ❌ 解压失败: {e}")
        tar_path.unlink()
        return False

    tar_path.unlink()
    _flatten(NASTRAN_DIR)

    _apply_linux_patches()

    print(f"  ✅ NASTRAN-95 就绪 ({len(list(NASTRAN_DIR.rglob('*')))} items)")
    return True


if __name__ == "__main__":
    sys.exit(0 if setup() else 1)
