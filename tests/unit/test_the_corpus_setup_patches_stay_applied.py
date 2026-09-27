"""The NASTRAN-95 setup patches must be idempotent, and must actually apply.

The patches are what makes the corpus run on Linux, so a patch that silently
stops applying is a gate failure with no visible cause.  Two ways that
happened, both measured:

* `setup()` returned EARLY when the tree was already present, so
  `_apply_linux_patches()` never ran again — a patch added after a checkout
  had been prepared once could never reach it.  The tree looks ready, so
  nothing ever applies it.
* the loop tested `if old in text` FIRST, which is not idempotent when the
  replacement text CONTAINS the anchor it replaced (btstrp.f's does — the
  marker line is kept).  Running it repeatedly appended the block again,
  leaving three copies of the declaration.

These check the MECHANISM against a scratch tree, so they need no corpus
checkout and cannot damage one.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_MOD_PATH = (Path(__file__).resolve().parents[2]
             / "scripts_v2" / "util" / "corpus_setup" / "setup_nastran95.py")


def _load(tmp_root: Path):
    """Load the module with its NASTRAN_DIR pointed at a scratch tree."""
    spec = importlib.util.spec_from_file_location("_setup_nastran95", _MOD_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.NASTRAN_DIR = tmp_root
    return mod


#: The real shapes the patch anchors on: btstrp.f's marker line is KEPT in
#: the replacement (that is what broke idempotency), and NASINFO carries the
#: TIM switch the file's own section 2 documents.
_BTSTRP = """\
      character*1 pthsep
      common /pthblk/ pthsep
C
  100 MACH = 19
      MCHNAM = COMPUT(MACH)
      MACHOS = COMPOS(MACH)
      SYSBUF = MCONST(MACH)
      IBMCDC = 1
      IF (MACH.EQ.2 .OR. MACH.EQ.4) IBMCDC = 0
C
      if (mach.EQ.19) then
         pthsep = char(92)      ! \\
      else
         pthsep = char(47)      ! /
      end if
"""

_NASINFO = (
    "LPP =    -99  OUTPUT LINES PER PAGE                                [50]\n"
    "TIM =    -99  MUST BE 16 AND FOLLOWED BY 16 GINO TIMINGS IN NEXT 2 "
    "LINES  [16]\n"
    "               3.20  39.00  33.00  29.00  30.00  2.125  12.00   3.00\n"
)

_NML = "&directories\n  rfdircty = 'dmap\\rf'\n/\n"


def _tree(tmp_path: Path) -> Path:
    root = tmp_path / "NASTRAN-95"
    (root / "source" / "mds").mkdir(parents=True)
    (root / "bin").mkdir(parents=True)
    (root / "dmap" / "rf").mkdir(parents=True)
    (root / "source" / "mds" / "btstrp.f").write_text(_BTSTRP)
    (root / "bin" / "nastran.nml").write_text(_NML)
    (root / "dmap" / "rf" / "NASINFO").write_text(_NASINFO)
    return root


def test_the_patches_apply(tmp_path):
    mod = _load(_tree(tmp_path))
    root = mod.NASTRAN_DIR

    mod._apply_linux_patches()

    assert "GET_ENVIRONMENT_VARIABLE" in (
        root / "source" / "mds" / "btstrp.f").read_text()
    assert "rfdircty = 'dmap/rf'" in (root / "bin" / "nastran.nml").read_text()
    assert "TIM =     16" in (root / "dmap" / "rf" / "NASINFO").read_text()


def test_the_patches_are_idempotent(tmp_path):
    """Applying them twice must equal applying them once.

    The btstrp.f anchor line survives into its own replacement, so an
    `old in text` test would append the block on every run.
    """
    mod = _load(_tree(tmp_path))
    root = mod.NASTRAN_DIR
    files = [root / "source" / "mds" / "btstrp.f",
             root / "bin" / "nastran.nml",
             root / "dmap" / "rf" / "NASINFO"]

    mod._apply_linux_patches()
    once = {f: f.read_text() for f in files}
    mod._apply_linux_patches()
    twice = {f: f.read_text() for f in files}

    for f in files:
        assert once[f] == twice[f], (
            f'{f.name} changed on the second run — the patch is not '
            f'idempotent, so every setup call appends to it again')

    decl = (root / "source" / "mds" / "btstrp.f").read_text()
    assert decl.count("character*512 envv") == 1, (
        "the declaration was appended more than once")


def test_setup_patches_an_already_present_tree(tmp_path):
    """`setup()` must not skip the patches just because the tree exists.

    It used to return early on an existing tree, so a patch added later never
    reached a checkout that had been prepared once — and this is exactly the
    path every run after the first one takes.
    """
    mod = _load(_tree(tmp_path))
    root = mod.NASTRAN_DIR

    assert mod.setup() is True

    assert "TIM =     16" in (root / "dmap" / "rf" / "NASINFO").read_text(), (
        'setup() reported success on an existing tree but left it unpatched')
    assert "GET_ENVIRONMENT_VARIABLE" in (
        root / "source" / "mds" / "btstrp.f").read_text()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
