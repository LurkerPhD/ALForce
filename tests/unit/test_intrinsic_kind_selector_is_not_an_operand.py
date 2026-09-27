"""内建的 ``KIND=`` 关键字实参是类型选择子，绝不能当值传参。

语料事实（eddK census，`SRC/cgedmd.cpp:494`，源码 `cgedmd.f90:1012`）：

```fortran
INTEGER, PARAMETER :: WP = real32                     ! 511
...
W(i,j) = CMPLX(RWORK(N+i),ZERO,KIND=WP)*W(i,j)        ! 1012
```

发射成

```cpp
f2c::cmplx_float(rwork[...], zero, wp) * w[...]
```

```
error: 'wp' was not declared in this scope; did you mean 'w'?
```

**两处独立缺陷叠在一起**：

1. `KIND=WP` 这个**类型选择子**被当成第三个位置实参传了出去 ——
   Fortran 规定 KIND 决定结果 kind（F2018 16.9.x），运行期
   `f2c::cmplx_float` 的返回类型已经带了这个宽度，它不是操作数。
2. `wp` 是 PARAMETER 常量，**没有存储**（Fortran 不为具名常量发链接符号），
   所以第 1 条漏出的那个名字必然是未声明的。

**权威数据本来就是对的**：实测
`intrinsic_module_kind('real32') == 4`，`eval_kind_constant` 能算出
`wp = 4`（它的注释里就写明支持 ISO_FORTRAN_ENV 的 kind 名）。缺陷是
**没有人问它** —— `_intrinsic_kind_arg` 是 kind 选择子的权威，但它只有一个
调用点，服务于 `INT/IFIX/IDINT/FLOAT/REAL` 五个内建，`CMPLX` 不在其中。

**修法是通用的**：在通用实参组装处识别并**剔除** `KIND=`，而不是给 CMPLX
加特例 —— 否则下一个带 KIND 的内建同样会漏。实测语料里 `KIND=` 共 228 处
（全是 `KIND=WP`，8 个文件）。

本文件断言三件事：
1. **机理**：`KIND=` 不进入运行期调用的实参表（各种拼写）；
2. **同一形状的夹具**（原来转译的是 git-ignored 的
   ``benchmarks/lapack/SRC/cgedmd.f90``）：三种拼写**写在同一个 TU 里**，
   整个单元转换后编译通过；
3. **反向红线**：真正的第二个操作数（非 KIND）**不能**被误删。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 900)
    return subprocess.run(cmd, **kw)


def _convert(tmp_path, files, name="t.f90"):
    src = tmp_path / "src" / "SRC"
    src.mkdir(parents=True)
    for rel, text in files.items():
        (src / rel).write_text(text)
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(tmp_path / "src"), "-o", str(out)])
    return out, r


def _compile(out, name, extra_inc=""):
    cpp = list(out.glob(f"**/{name}.cpp"))
    assert cpp, f"no {name}.cpp emitted"
    return _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
                 "-I", str(ROOT / "src")] +
                ([extra_inc] if extra_inc else []) + [str(cpp[0])]), cpp[0]


# The three spellings of a kind selector, all of which must be dropped —
# and, since R90, also determines WHICH complex constructor is used
# (``CMPLX``'s KIND names the COMPONENT width, so it is a different runtime
# helper, not a third operand).  The fixture's ``wp`` is real32, so
# ``KIND=wp`` is a COMPLEX(4) and the other two are COMPLEX(8).
_SPELLINGS = [
    ("named_param", "KIND=wp", "cmplx_float"),
    ("literal", "KIND=8", "cmplx_double"),
    ("intrinsic_module", "KIND=real64", "cmplx_double"),
]

_FIXTURE = """\
subroutine t( rw, w )
  use, intrinsic :: iso_fortran_env, only: real32, real64
  implicit none
  integer, parameter :: wp = real32
  real(wp) :: rw(*), w(*)
  w(1) = CMPLX(rw(1), 0.0_wp, {sel}) * w(1)
end subroutine
"""

# 三种拼写同处一个 TU（端到端"整个单元编得过"）：选择子被剔除之后，各拼写
# 之间不能互相干扰。
_ALL_FIXTURE = """\
subroutine tall( rw, zi, w )
  use, intrinsic :: iso_fortran_env, only: real32, real64
  implicit none
  integer, parameter :: wp = real32
  real(wp) :: rw(*), w(*)
  real(8)  :: zi
  w(1) = CMPLX(rw(1), 0.0_wp, KIND=wp)     * w(1)
  w(2) = CMPLX(rw(2), 0.0_wp, KIND=8)      * w(2)
  w(3) = CMPLX(rw(3), 0.0_wp, KIND=real64) * w(3)
  w(4) = CMPLX(rw(4), zi)                  * w(4)
end subroutine
"""


@pytest.mark.parametrize("tag,sel,ctor", _SPELLINGS,
                         ids=[s[0] for s in _SPELLINGS])
def test_a_kind_selector_never_reaches_the_runtime_call(tmp_path, tag, sel, ctor):
    """`KIND=` 是类型选择子：剔除后调用只剩真正的操作数。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, r = _convert(tmp_path, {"t.f90": _FIXTURE.format(sel=sel)})
    rc, cpp = _compile(out, "t")
    text = cpp.read_text()
    call = [ln for ln in text.splitlines() if "cmplx_" in ln]
    assert call, "the fixture must still exercise CMPLX:\n" + text[:800]
    line = call[0]
    for leaked in ("wp", "real64", "KIND"):
        assert leaked not in line, (
            f"[{tag}] KIND 选择子 `{leaked}` 漏进了运行期调用 —— "
            "它是类型选择子、不是操作数，且 PARAMETER 常量没有存储，"
            "发射出来即未声明：\n" + line)
    # …and it picks the constructor whose component width KIND asked for.
    # Dropping the selector but keeping the single-precision helper was the
    # second half of R90: the call compiled and looked fine, but a CMPLX
    # declared COMPLEX(8) silently lost half its mantissa.
    assert ctor in line, (
        f"[{tag}] `{sel}` 应选 `f2c::{ctor}`（结果种类由 KIND 决定），实测：\n"
        + line)
    assert rc.returncode == 0, f"[{tag}] " + rc.stderr[:2000]


def test_a_real_second_operand_survives(tmp_path):
    """反向红线：真正的第二个操作数不能被当成 KIND 删掉。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, r = _convert(tmp_path, {"t.f90":
        "subroutine t( rw, zi, w )\n"
        "  implicit none\n"
        "  real*8 :: rw(*), zi, w(*)\n"
        "  w(1) = CMPLX(rw(1), zi) * w(1)\n"
        "end subroutine\n"})
    rc, cpp = _compile(out, "t")
    line = [ln for ln in cpp.read_text().splitlines() if "cmplx" in ln][0]
    assert "zi" in line, (
        "`CMPLX(re, im)` 的第二个操作数必须保留，不能被当作 KIND 剔除：\n"
        + line)


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_a_unit_using_every_spelling_compiles(tmp_path):
    """同一形状的夹具：`cgedmd.f90:1012` 的

        W(i,j) = CMPLX(RWORK(N+i),ZERO,KIND=WP)*W(i,j)

    三种拼写**同处一个 TU**，整个单元必须编译通过。

    `WP` 是 `INTEGER, PARAMETER :: WP = real32`，没有存储；`KIND=` 选择子只要
    漏出一个名字，整个 TU 就编不过 —— 这正是语料里 8 个文件 228 处的形状。
    """
    out, r = _convert(tmp_path, {"tall.f90": _ALL_FIXTURE})
    cpp = list(out.glob("**/tall.cpp"))
    assert cpp, ("no tall.cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-400:])
    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
               "-I", str(ROOT / "src"), str(cpp[0])])
    assert rc.returncode == 0, (
        "`WP` 是 `INTEGER, PARAMETER :: WP = real32`，没有存储；"
        "`CMPLX(...,KIND=WP)` 的 KIND 选择子不该出现在实参里：\n"
        + rc.stderr[:2500])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
