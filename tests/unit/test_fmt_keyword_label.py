"""``FMT = <label>`` must resolve the FORMAT label exactly as the position form does.

Source: `benchmarks/lapack/BLAS/TESTING/sblat2.f` (and its 23 siblings).  The
keyword form is the one LAPACK actually uses::

    READ( NIN, FMT = 9984, END = 80 )SNAMET, LTESTT          ! line 276
    9984 FORMAT( A10, L2 )                                   ! line 431

The generated code kept the *label number* as if it were a format argument::

    sblat2.cpp:3267: error: no matching function for call to 'read(f2c_i8&, int)'
        auto _f2c_r = f2c::read(nin, 9984);
    io.h:2262: note: candidate: 'f2c::read(int, const char*)' (near match)

— 15 sites x 2 diagnostics each in the corpus.

**迁移(2026-10-11)**: 「两种拼写(``FMT = 9984`` 与 ``9984``)产出同一个格式」那
条文本判据已迁 ``tests/codegen_check/fmt_keyword_label_resolves.f``: 夹具把每条
``FMT=`` 语句紧挨着放一条位置形式的同一语句, 于是 ``COUNT 2`` 就是那条语言规则
本身; 另有 ``NOT f2c::read(nin, 9984)`` 钉住语料那个编译错误的文本形态.

**留在这里的是编译那一条**, 且只能是 unit: 由**外部队**的 ``read`` 实际编一遍
—— ``f2c::read`` 没有整数格式的重载(不像内部单元的 ``f2c::sscanf`` 路径有一个
Hollerith 重载会把整数**悄悄吞掉**, 那里编译通过不是证据), 只有外部队在
语料里是**响亮地**失败. codegen_check 只比对文本, 不建 C++.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# The program, written once.  ``{FMT}`` is replaced by the two spellings.
READ_WRITE = """\
      PROGRAM RW{FMTKW}
      CHARACTER*10 SNAMET
      CHARACTER*20 LINE
      LOGICAL LTEST
      INTEGER NIN, N
      NIN = 5
      N = 42
      READ( NIN, {FMT}9984 )SNAMET
      READ( LINE, {FMT}9984 )SNAMET, LTEST
      WRITE( LINE, {FMT}9985 )N
 9984 FORMAT( A10, L2 )
 9985 FORMAT( 'N=', I4 )
      END
"""


def _program(keyword: bool) -> str:
    """The fixture, spelled with the keyword form or the position form."""
    return READ_WRITE.format(FMT="FMT = " if keyword else "",
                             FMTKW="KW" if keyword else "PS")


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 300)
    return subprocess.run(cmd, **kw)


def test_an_external_unit_format_label_compiles(tmp_path):
    """The corpus failure: ``READ( NIN, FMT = 9984 )`` must not pass a label as a format.

    ``f2c::read`` has no integer-format overload (unlike the internal-unit
    ``f2c::sscanf`` path), so a label left unresolved is a hard compile error —
    which is exactly how the corpus reported it.
    """
    if shutil.which("g++") is None:
        pytest.skip("g++ is required to compile the generated unit")

    src = tmp_path / "ext.f"
    src.write_text(_program(True))
    out = tmp_path / "ext"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    gen = list(out.glob("*.cpp"))
    assert gen, "no .cpp emitted for the external-unit fixture"

    r = _run(["g++", "-std=c++17", "-O1", "-I", str(out),
              "-I", str(out / "runtime"), "-fsyntax-only", str(gen[0])])
    assert r.returncode == 0, (
        "a FORMAT label in the keyword spelling reached the runtime as an "
        "integer, which no f2c::read overload accepts:\n" + r.stderr[:2500])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
