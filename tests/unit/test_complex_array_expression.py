"""复数数组表达式：`conjg(区段)` 与 `复数标量 × 复数数组`。

语料事实（eddJ baseline，`SRC/claqz2.cpp:185`，源码 `claqz2.f`）：

```fortran
A( KWTOP:KWBOT, KWTOP-1 ) = A( KWTOP, KWTOP-1 ) *CONJG( QC( 1, 1:JW-ND ) )
```

**一条表达式里叠了三层**，每一层单独都要修，而后一层被前一层掩盖
（第一层报错时看不到第二层）：

1. `f2c::conjg` 只有标量重载 ——
   `error: no matching function for call to 'conjg(f2c::arr<f2c_c8, 1>)'`
2. `operator*(S, arr)` 的 `enable_if` 是 `std::is_arithmetic_v<S>`，把 **COMPLEX
   标量**挡掉了 ——
   `error: no match for 'operator*' (operand types are 'f2c_c8' and 'f2c::arr<f2c_c8, 1>')`
3. `operator*(arr, S)` 同一个 `enable_if` —— 它在第 2 层放行之后才露出来。

Fortran 的数组表达式语义里这三件事都是**普通写法**（F2018 10.2：标量与数组
的运算逐元素进行），所以缺的是运行期能力，不是 lowering 缺席。

**为什么用运行期而不是 lowering**（仓库自己的分工，见 `expr_hir` 的
`SQRT/ABS` 分发注释）：`ABS` 不在 `ELEMENTAL_ARRAY_IMPLIED_DO` 里，因为它有
**直接的 `f2c::abs` 数组重载**，所以裸 `ABS(d)` 保持直接数组调用。`CONJG`
是同一处境 —— 给它同一条数组重载即可，区段实参不需要任何展开。

**途中我试过并回退的一条路**（记录在此，免得再走）：把数组 **区段**
（`x(1:n)`，HIR 里是 `HirSubstringRef`，**不是** `HirArrayRef`）也判成数组
表达式，让 `SQRT(ABS(x(1:n)))` 走 `f2c::ido` 标量化。回退原因：`_elementalize_expr`
与 `_elemental_loop_size` 都只认**裸数组变量**，于是发出
`f2c::ido(1, 0, [&](int _i){ return std::sqrt(f2c::abs(x.slice({1,n}))); })`
—— **循环长度 0，且整区段被当成标量传参**，是**静默错答**而非报错。
实测语料里没有"elemental 内建作用于区段"的站点（仅有的 4 处
`CONJG(section)` 由本条新增的数组重载承担），所以正确做法是回退，
而不是补齐一条无人使用、且需要连带改两处展开逻辑的路径。

本文件断言两件事：
1. **同一形状的夹具**（原来转译的是 git-ignored 的
   ``benchmarks/lapack/SRC/claqz2.f``）：``scalar * CONJG(section)`` 与
   ``数组 * 复数标量`` 转换后编译通过；
2. **机理**：三条能力由一个小 TU 直接钉住（不经过整个管线）。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# `claqz2.f:185` 那个表达式的形状，最小化：复数标量 × CONJG(复数区段)，
# 外加反方向（数组 × 复数标量），三层各来一次。
_CARR_SRC = """\
      SUBROUTINE CARR( A, QC, Z, N )
      COMPLEX            A( N ), QC( N ), Z
      A( 1:N ) = A( 1 )*CONJG( QC( 1:N ) )
      A( 1:N ) = A( 1:N )*Z
      END
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 900)
    return subprocess.run(cmd, **kw)


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_complex_scalar_times_conjg_of_a_section_compiles(tmp_path):
    """`scalar * CONJG(section)` 必须编译（语料 `claqz2.f` 的形状）。

    修前（eddJ baseline）三层依次报错，见本文件 docstring。
    """
    src = tmp_path / "src"
    (src / "SRC").mkdir(parents=True)
    (src / "SRC" / "carr.f").write_text(_CARR_SRC)

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    cpp = list(out.glob("**/carr.cpp"))
    assert cpp, ("no carr.cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    text = cpp[0].read_text()
    assert "conjg(" in text, "the fixture must still exercise CONJG"

    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
               "-I", str(ROOT / "src"), str(cpp[0])])
    assert rc.returncode == 0, (
        "复数数组表达式缺运行期支持。三层依次是：conjg 无数组重载；"
        "operator*(S, arr) 与 operator*(arr, S) 的 enable_if 只收算术标量，"
        "把 COMPLEX 标量挡在外面：\n" + rc.stderr[:2500])


def test_the_runtime_supports_complex_array_expressions():
    """机理：三条能力由一个小 TU 直接钉住（不经过整个管线）。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    src = _src_dir()
    assert src is not None, "no runtime source dir found"
    t = src / "t.cpp"
    t.write_text(
        '#include "runtime/common.h"\n'
        "void f(f2c::arr<f2c_c8, 1>& a) {\n"
        "    f2c_c8 s{1.0, 2.0};\n"
        "    auto x = f2c::conjg(a);   // 1. array overload of conjg\n"
        "    auto y = s * a;           // 2. complex scalar on the LEFT\n"
        "    auto z = a * s;           // 3. complex scalar on the RIGHT\n"
        "    (void)x; (void)y; (void)z;\n"
        "}\n")
    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", src, str(t)])
    assert rc.returncode == 0, (
        "Fortran 的数组表达式语义要求这三条都成立（F2018 10.2）：\n"
        + rc.stderr[:2000])


def _src_dir():
    """A temp dir that has the runtime headers under ``runtime/``."""
    import tempfile
    d = Path(tempfile.mkdtemp())
    shutil.copytree(ROOT / "src" / "runtime", d / "runtime")
    return d


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
