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

Both text verdicts now live in
``tests/codegen_check_multi/external_declaration_beats_a_module_procedure``
(the two panels carry different argument names, so each assertion is unique in
the merged ``--multi`` text); what stays here is the per-translation-unit
``g++ -fsyntax-only``, which codegen_check cannot express.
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
    """编译判据：错绑到模块符号就是编译错误本身。

    生成文本那一半已迁
    ``tests/codegen_check_multi/external_declaration_beats_a_module_procedure``
    （``CHECK: HAS F2C_ABI_PROC(sisnanx)(f2c_arg(v))`` 钉 EXTERNAL 面板够到顶层
    过程；``CHECK: NOT F2C_ABI_MODULE(la_xisnanx, sisnanx)(f2c_arg(v))`` 钉它**没有**
    被 mangling 到模块符号；``CHECK: HAS F2C_ABI_MODULE(la_xisnanx, sisnanx)(f2c_arg(w))``
    钉 USE 面板仍走模块 —— 两个 panel 实参名不同，所以并发在 --multi 合并文本里唯一）。
    留在这里的是 codegen_check 表达不了的那一半：caller 的 ``g++ -fsyntax-only``。
    """
    cpp, r = _convert(tmp_path, {"caller.f": EXTERNAL_CALLER,
                                 "laxisnanx.f90": MODULE_SRC,
                                 "sisnanx.f": TOPLEVEL_SRC}, "ext")
    assert cpp, ("no .cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    caller = next((p for p in cpp if "caller" in p.name), None)
    assert caller is not None, [p.name for p in cpp]

    for c in cpp:
        if "caller" not in c.name:
            continue
        rr = _run(["g++", "-std=c++17", "-O1", "-I", str(c.parent),
                   "-I", str(c.parent / "runtime"), "-fsyntax-only", str(c)])
        assert rr.returncode == 0, (
            "the generated caller did not compile:\n" + rr.stderr[:2000])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
