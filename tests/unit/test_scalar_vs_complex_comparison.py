"""标量与 COMPLEX 比较：两个方向都必须可编译。

语料事实（eddK baseline，`SRC/clahqr.cpp:145`，源码 `clahqr.f:345`）：

```fortran
COMPLEX            ZERO, ONE          ! 行 210
PARAMETER          ( ZERO = ( 0.0e0, 0.0e0 ), ... )
REAL               RZERO, RONE, HALF  ! 行 213
...
TST = CABS1( H( K-1, K-1 ) ) + CABS1( H( K, K ) )   ! 行 344，TST 是 REAL
IF( TST.EQ.ZERO ) THEN                              ! 行 345
```

```
clahqr.cpp:145:21: error: ambiguous overload for 'operator=='
  (operand types are 'f2c_r4' {aka 'float'} and 'f2c_c8')
```

Fortran 规定 `REAL == COMPLEX` 合法（F2018 10.1.5.2.2：数值类型按表提升，
REAL 提升为虚部为零的 COMPLEX），所以**缺的是运行期能力，不是 lowering 缺席**。

**根因是不对称**：`common.h` 的算术运算符**有**「标量在左」的镜像
（`operator+(f2c_r8 s, f2c_c8 a)` 等，行 339-345），**比较运算符没有** ——
所有混合比较都是「复在左」：

```
operator==(f2c_c8, f2c_r4)   ✓      operator==(f2c_r4, f2c_c8)   ✗
operator==(f2c_c8, int)      ✓      operator==(f2c_i4, f2c_c8)   ✗
```

于是 `float == c8` 有两个同样好的候选：内建 `operator==(float,float)`
（右操作数经 `f2c_c8` 的转换运算符/构造函数得 float？不——经 `c8 → float`？）
与 `operator==(c8,c8)`（左操作数 float → c8）—— 两者都不比对方更优，歧义。

**实测缺失集**（有序矩阵探测，`{float,double,int} × {c8,c16}` 完整叉积）：

| 左 | 右 | `==` / `!=` |
|---|---|---|
| `f2c_r4` | `f2c_c8` / `f2c_c16` | 缺 |
| `f2c_r8` | `f2c_c8` / `f2c_c16` | 缺 |
| `f2c_i4` | `f2c_c8` / `f2c_c16` | 缺 |
| `double` 字面量 | `f2c_c8` / `f2c_c16` | 缺（`double` 是**独立类型**，必须单独给） |
| `int` 字面量 | `f2c_c8` / `f2c_c16` | 缺（同上） |

**不是回归**：`git log -- src/runtime/common.h` 显示本轮提交
（`e2e7f5ce`/`57f4a196`/`9b292dbc`/`d620307b`/`25919da1`）**一个都没碰
common.h**。baseline 构建**没有 `-k`**，所以它停在**第一个**失败 ——
每轮 edd 修掉一个，就露出队列里的下一个。这是下一个根因。

本文件断言两件事：
1. **机理**：完整有序矩阵在一个 TU 里全部可编译（不经过整个管线）；
2. **同一形状的夹具**（原来转译的是 git-ignored 的
   ``benchmarks/lapack/SRC/clahqr.f``）：``REAL`` 与 ``COMPLEX`` 参数比较的
   单元转换后编译通过。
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


def _src_dir():
    """A temp dir that has the runtime headers under ``runtime/``."""
    import tempfile
    d = Path(tempfile.mkdtemp())
    shutil.copytree(ROOT / "src" / "runtime", d / "runtime")
    return d


# The COMPLETE ordered matrix.  Every pair is Fortran-legal (F2018 10.1.5.2.2
# numeric promotion) and every pair must be unambiguous in BOTH directions.
# Generated with a macro so a missing mirror shows up as a compile error at a
# line that names the pair.
_MATRIX = [
    # scalar-left / complex-right — the family that was missing
    ("f2c_r4", "f2c_c8"), ("f2c_r4", "f2c_c16"),
    ("f2c_r8", "f2c_c8"), ("f2c_r8", "f2c_c16"),
    ("f2c_i4", "f2c_c8"), ("f2c_i4", "f2c_c16"),
    # bare literal types are DISTINCT from the typedefs on some ABIs
    ("double", "f2c_c8"), ("double", "f2c_c16"),
    ("int", "f2c_c8"), ("int", "f2c_c16"),
    # complex-left / scalar-right — must keep working
    ("f2c_c8", "f2c_r4"), ("f2c_c8", "f2c_r8"), ("f2c_c8", "f2c_i4"),
    ("f2c_c8", "double"), ("f2c_c8", "int"),
    ("f2c_c16", "f2c_r4"), ("f2c_c16", "f2c_r8"), ("f2c_c16", "f2c_i4"),
    ("f2c_c16", "double"), ("f2c_c16", "int"),
    # complex-complex, both orders
    ("f2c_c8", "f2c_c8"), ("f2c_c16", "f2c_c16"),
    ("f2c_c8", "f2c_c16"), ("f2c_c16", "f2c_c8"),
    # pure real/integer — must keep working
    ("f2c_r4", "f2c_r4"), ("f2c_r8", "f2c_r8"), ("f2c_i4", "f2c_i4"),
    ("f2c_r4", "f2c_r8"), ("f2c_r4", "f2c_i4"), ("f2c_r8", "f2c_i4"),
]


def test_the_runtime_compares_a_scalar_against_a_complex_both_ways():
    """机理：完整有序矩阵必须在一个 TU 里全部编译通过。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    src = _src_dir()
    body = []
    for i, (lt, rt) in enumerate(_MATRIX):
        body.append(f"    {{ {lt} a{{}}; {rt} b{{}};")
        body.append("      bool x = (a == b); bool y = (a != b); (void)x; (void)y; }")
        body.append(f"    // [{i}] {lt} vs {rt}")
    t = src / "t.cpp"
    t.write_text(
        '#include "runtime/common.h"\n'
        "void probe() {\n" + "\n".join(body) + "\n}\n")
    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", src, str(t)])
    assert rc.returncode == 0, (
        "标量与 COMPLEX 的比较缺镜像重载。Fortran 把标量提升为虚部为零的"
        " COMPLEX 再比（F2018 10.1.5.2.2），所以两个方向都必须可用；"
        "算术运算符已有「标量在左」的镜像，比较运算符没有：\n"
        + rc.stderr[:3000])


# `clahqr.f:210-213,345` 的形状，最小化：`TST` 是 REAL、`ZERO` 是
# ``PARAMETER`` 的 COMPLEX，`IF( TST.EQ.ZERO )` 在 Fortran 下合法
# （F2018 10.1.5.2.2 把 REAL 提升为虚部为零的 COMPLEX）。
_CMP_SRC = """\
      SUBROUTINE CMP( TST )
      COMPLEX            ZERO
      REAL               TST
      PARAMETER          ( ZERO = ( 0.0e0, 0.0e0 ) )
      IF( TST.EQ.ZERO ) THEN
         TST = 1.0e0
      END IF
      END
"""


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_a_real_vs_complex_comparison_compiles(tmp_path):
    """`IF( TST.EQ.ZERO )`（REAL vs COMPLEX）必须可编译。

    修前（eddK baseline）在发射出的 `clahqr.cpp:145` 报歧义，见本文件 docstring。
    """
    src = tmp_path / "src"
    (src / "SRC").mkdir(parents=True)
    (src / "SRC" / "cmp.f").write_text(_CMP_SRC)

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    cpp = list(out.glob("**/cmp.cpp"))
    assert cpp, ("no cmp.cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    text = cpp[0].read_text()
    # The fixture must still exercise the REAL-vs-COMPLEX comparison.
    assert "tst == zero" in text, (
        "夹具必须仍包含 REAL 与 COMPLEX 的比较；实际发射里没有 "
        "`tst == zero`：\n" + "\n".join(
            ln for ln in text.splitlines() if "tst" in ln.lower())[:800])

    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
               "-I", str(ROOT / "src"), str(cpp[0])])
    assert rc.returncode == 0, (
        "`TST` 是 REAL、`ZERO` 是 COMPLEX，`TST.EQ.ZERO` 在 Fortran 下合法，"
        "但运行期缺「标量在左」的比较镜像：\n" + rc.stderr[:2500])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
