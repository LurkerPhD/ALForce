"""An explicit ``EXTERNAL`` must beat a same-named module procedure.

Source: `benchmarks/lapack/SRC/sgebal.f` (and cgebal/dgebal/zgebal + the
`?geev`/`?gebak` families) —::

    LOGICAL            SISNAN, LSAME
    EXTERNAL           SISNAN, LSAME, ISAMAX, SLAMCH, ...
    ...
    IF( SISNAN( C+CA+R+RA ) ) THEN

``SISNAN`` is the standalone `SRC/sisnan.f`.  LAPACK ALSO has
`SRC/la_xisnan.F90`, a module whose procedure of the same name is
``LA_ISNAN``'s implementation.  ``module_proc_map`` is keyed by procedure name
alone, so the module procedure claimed the name globally and the caller's call
was mangled to the module symbol::

    sgebal.cpp:161: error: '__la_xisnan_MOD_sisnan' was not declared in this
      scope
      if (F2C_ABI_MODULE(la_xisnan, sisnan)(f2c_arg(c + ca + r + ra)))

— a module that never defines that symbol for this caller, and a call that
would reach the WRONG routine even if it did link.

The fixture needs BOTH definitions present: with only one of them there is no
name to steal, and the conversion is correct either way (measured — `sgebal.f`
alone resolves `SISNAN` to the bare name, which is why the single-file probe
made this invisible).  Two panels:

  * the caller says ``EXTERNAL``  → the bare top-level procedure
  * the caller ``USE``s the module → the module procedure, still mangled
    (the fix must not break the ordinary module-procedure call)
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# A module procedure and a top-level procedure sharing one name, plus a caller
# that declares the name EXTERNAL (the LAPACK shape).
EXTERNAL_CALLER = """\
      PROGRAM PCALLER
      LOGICAL SISNANX, R
      EXTERNAL SISNANX
      REAL V
      V = 1.0
      R = SISNANX( V )
      WRITE(*,'(L2)') R
      END
"""

MODULE_SRC = """\
      MODULE LA_XISNANX
      INTERFACE LA_ISNAN
         MODULE PROCEDURE SISNANX
      END INTERFACE
      CONTAINS
      LOGICAL FUNCTION SISNANX( X )
      REAL X
      SISNANX = X .NE. X
      END FUNCTION SISNANX
      END MODULE LA_XISNANX
"""

TOPLEVEL_SRC = """\
      LOGICAL FUNCTION SISNANX( X )
      REAL X
      SISNANX = X .NE. X
      END FUNCTION SISNANX
"""

# The ordinary direction: a caller that USEs the module must still reach the
# module procedure through the mangled symbol.
MODULE_USER = """\
      PROGRAM PUSER
      USE LA_XISNANX, ONLY: LA_ISNAN
      REAL V
      V = 1.0
      IF ( LA_ISNAN( V ) ) THEN
         WRITE(*,'(A)') 'T'
      ELSE
         WRITE(*,'(A)') 'F'
      END IF
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def _convert(tmp_path, sources, sub):
    d = tmp_path / sub
    d.mkdir()
    for name, text in sources.items():
        (d / name).write_text(text)
    out = tmp_path / (sub + "_out")
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py")]
             + [str(d / n) for n in sources] + ["-o", str(out)])
    cpp = sorted(p for p in out.rglob("*.cpp") if "runtime" not in str(p))
    return cpp, r


@pytest.mark.skipif(shutil.which("gfortran") is None or shutil.which("g++") is None,
                    reason="gfortran pins the reference and g++ compiles the output")
def test_an_external_declaration_beats_a_same_named_module_procedure(tmp_path):
    """留在 unit —— 判据是「**caller 这一个 TU** 里有没有 mangled 名」; 见
    test_name_may_have_several_definers 里同一条裁定: codegen_check 单文件模式
    看一眼单个 stem 的 .cpp, multifile 的 `--multi` 把全部拼起来而模块自己的
    .cpp 本来就含那个串 ⇒ `NOT`/`HAS` 都会空转或误伤。只有 unit 能指定读某个
    TU。

    **2026-10-10 重审（实测）**: 上面这条「只有 unit 能指定读某个 TU」不成立 ——
    把断言**锚在调用点**（`...)(f2c_arg(v))` 只有调用点才有, 模块自己的定义写的是
    `(void* _p_x)`）就把「这次调用绑给了谁」钉死在同一份合并文本里; 两个 panel 的
    实参名取不同（V / W），`NOT` 也不会误伤对方。该判据已迁
    `tests/codegen_check_multi/external_declaration_beats_a_module_procedure`
    （实测: 三条 pattern 在正确树上分别为 1 / 0 / 1, 把 caller 的调用改成模块
    mangled 名后两条红）。留在这里的是每个 TU 的 `g++ -fsyntax-only` ——
    codegen_check 不编译, 那是它表达不了的第二个判据。
    """
    """The EXTERNAL caller must reference the top-level procedure, not the module."""
    cpp, r = _convert(tmp_path, {"caller.f": EXTERNAL_CALLER,
                                 "laxisnanx.f90": MODULE_SRC,
                                 "sisnanx.f": TOPLEVEL_SRC}, "ext")
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    caller = next((p for p in cpp if "caller" in p.name), None)
    assert caller is not None, [p.name for p in cpp]
    text = caller.read_text()

    # The caller's call must NOT carry the module mangling: `la_xisnanx` is
    # the module whose procedure shares the name, and this caller asked for
    # the TOP-LEVEL one.
    mangled = [ln for ln in text.splitlines()
               if "LA_XISNANX" in ln.upper() and "SISNANX" in ln.upper()
               and "MOD" in ln.upper()]
    assert not mangled, (
        "the caller declares SISNANX EXTERNAL, so its call must reach the "
        "TOP-LEVEL procedure — mangling it to the module symbol references a "
        "routine this caller never asked for (and, in LAPACK, one the module "
        "does not export under that name):\n" + "\n".join(mangled))

    for c in cpp:
        if "caller" not in c.name:
            continue
        rr = _run(["g++", "-std=c++17", "-O1", "-I", str(c.parent),
                   "-I", str(c.parent / "runtime"), "-fsyntax-only", str(c)])
        assert rr.returncode == 0, (
            "the generated caller did not compile:\n" + rr.stderr[:2000])


@pytest.mark.skipif(shutil.which("gfortran") is None or shutil.which("g++") is None,
                    reason="gfortran pins the reference and g++ compiles the output")
def test_a_use_imported_module_procedure_is_still_mangled(tmp_path):
    """The other direction must not regress: USE reaches the module procedure."""
    cpp, r = _convert(tmp_path, {"user.f": MODULE_USER,
                                 "laxisnanx.f90": MODULE_SRC}, "use")
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    user = next((p for p in cpp if "user" in p.name), None)
    assert user is not None, [p.name for p in cpp]
    text = user.read_text()
    assert "F2C_ABI_MODULE(LA_XISNANX" in text.upper(), (
        "a call to a USE-imported module procedure must keep the mangled "
        "module symbol — the EXTERNAL rule must not swallow it:\n"
        + "\n".join(ln for ln in text.splitlines() if "ISNAN" in ln.upper()))


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
