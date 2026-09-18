"""复数除法不许在中间量溢出 —— 与 gfortran 的复数除法语义一致。

### 语料事实（edd 门禁 TEST 5，`zctest` 的 ZCPOSV 段 80/416 失败）

`benchmarks/lapack/SRC/zcposv.f` 的单精度迭代精化失败后会退回双精度：

```fortran
40   CONTINUE
     CALL ZPOTRF( UPLO, N, A, LDA, INFO )
     IF( INFO.NE.0 ) RETURN
```

`zctest` 的 `zdrvac` 用 `ZLATB4('ZPO', 9, ...)` 生成 **type 9** 矩阵，
其 `ANORM = LARGE = 1/SMALL ≈ 4.0E+292`（`zlatb4.f` 的 PO 分支）。
`ZPOTRF2`/`ZPOTRF` 的内部是 `ZTRSM`，而 `ZTRSM` 在解三角方程时做的是
**复数除法**：

```
A(1,1) ≈ 1.74E+146,   A(1,2) ≈ 5.2E+291 - 4.6E+291i
A(1,2) := A(1,2) / conjg(A(1,1))     ← 期望 4.9E+145 量级
```

运行期的 `f2c_c16 operator/(f2c_c16, f2c_c16)` 写成朴素公式：

```cpp
inline f2c_c16 operator/(f2c_c16 a, f2c_c16 b) {
    f2c_r8 d = b.r*b.r + b.i*b.i;
    return {(a.r*b.r + a.i*b.i)/d, (a.i*b.r - a.r*b.i)/d};
}
```

分子 `a.r*b.r = 5.2E+291 × 1.74E+146 = 9.1E+437` **超出 double 量程
（max 1.8E+308）→ Inf**，尽管商本身只有 3.0E+145。于是：

```
ZTRSM 把 A(1,2) 写成 Inf
  → ZHERK 更新后 A(2,2) = -|Inf|² = -Inf
  → ZPOTRF2 的 AJJ = DBLE(A(2,2)) = -Inf  →  AJJ.LE.ZERO 成立
  → ZPOTRF 返回 INFO=2
  → ZCPOSV 的 CPOTRF 早先已置 ITER=-3 → 走 40 退回双精度 → INFO=2 直接 RETURN
  → 80 个检查的 RESULT(1) 全是 9.0072E+15 = 2/EPS（阈值比较的饱和值）
```

参考实现（gfortran 内联）给出有限值，实测对拍：

```
初始  A(1,2) = 5.2E+291 - 4.6E+291i      (两边一致)
除法后 参考 = 4.9E+145 量级（有限）       我们 = Inf + Infi
```

这不是"差几个 ulp"：正确结果是有限数，我们是 Inf。

修法是让复数除法按 Smith 的缩放算法做（分子分母同除 `max(|b.r|,|b.i|)`），
使中间积始终有界；这正是 gfortran/CFortran 编译 `COMPLEX/COMPLEX` 的做法，
与已有的 `ABS(complex)` 走 `hypot`（`test_complex_abs_does_not_overflow.py`）
是同一类问题。

本文件断言：
1. 红利巨大、除数巨大 → 商有限（c16，c8 各一条）；
2. 常规值仍精确（回归）；
3. 巨大除数（分母本身接近上溢）不产生 Inf/NaN。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INC = ROOT / "src"

_PROG = r"""
#include "runtime/common.h"
#include <cstdio>
#include <cmath>
int main() {
    // 1. zcposv/ztrsm 的真实量级（逐位取自 zctest 的 type 9 输入）：
    //    A(1,2)/conjg(A(1,1))，A(1,1) 已被 SQRT 覆盖成纯实数
    f2c_c16 a = {8.803850345319654E+291, -4.6809623287567215E+291};
    f2c_c16 b = {1.7419570622370545E+146, -0.0};
    f2c_c16 q = a / b;
    std::printf("c16_big_r=%.17E\n", q.r);
    std::printf("c16_big_i=%.17E\n", q.i);
    std::printf("c16_big_finite=%d\n",
                (std::isfinite(q.r) && std::isfinite(q.i)) ? 1 : 0);

    // 2. 常规值必须精确（回归）—— (1+i)/(1-i) = i
    f2c_c16 o = {1.0, 1.0}, t = {1.0, -1.0};
    f2c_c16 r2 = o / t;
    std::printf("c16_unit_r=%.16E\n", r2.r);
    std::printf("c16_unit_i=%.16E\n", r2.i);

    // 3. 单精度同型：(5.2E+37, -4.6E+37) / (1.7E+37, 0)
    f2c_c8  a8 = {5.2E+37f, -4.6E+37f};
    f2c_c8  b8 = {1.7E+37f, 0.0f};
    f2c_c8  q8 = a8 / b8;
    std::printf("c8_big_finite=%d\n",
                (std::isfinite((double)q8.r) && std::isfinite((double)q8.i)) ? 1 : 0);

    // 4. 分母两个分量都巨大时，分母自身的平方会先溢出
    //    1/(1E200+1E200i) = 5E-201 - 5E-201i，而不是 0
    f2c_c16 c = {1.0, 0.0};
    f2c_c16 d = {1.0E+200, 1.0E+200};
    f2c_c16 r4 = c / d;
    std::printf("c16_bigden_r=%.8E\n", r4.r);
    std::printf("c16_bigden_i=%.8E\n", r4.i);

    // 5. 实数除复数（s / z）也必须走同一条路径
    f2c_c16 r5 = 1.0 / d;
    std::printf("c16_rslashz_r=%.8E\n", r5.r);
    return 0;
}
"""


def _run(tmp_path: Path):
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    cpp = tmp_path / "p.cpp"
    cpp.write_text(_PROG)
    exe = tmp_path / "p"
    r = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(RUNTIME_INC), str(cpp),
         "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, "探针没编过：\n" + r.stderr[:2000]
    return subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)


def _val(out: str, key: str) -> str:
    for line in out.splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1]
    raise AssertionError(f"{key} 没打印：\n{out}")


def _f(out: str, key: str) -> float:
    return float(_val(out, key))


def test_huge_operands_do_not_overflow(tmp_path):
    """红线：语料里那一次除法必须是有限数，且等于参考实现的取值。

    朴素公式的中间积 8.80E291 × 1.74E146 = 1.53E438 溢出成 Inf，而真正的商
    只有 5.05E145 量级。期望值 `5.053999628448695E+145 /
    -2.687185826925803E+145` 是参考实现（gfortran 编译的 ZTRSM）在同一份
    输入上的逐位输出。
    """
    got = _run(tmp_path)
    assert _val(got.stdout, "c16_big_finite") == "1", (
        "复数除法的中间积溢出了（分子 a.r*b.r = 1.53E438 > DBL_MAX）。\n"
        "  zcposv 在 type 9（ANORM=1/SMALL≈4.0E292）上因此让 ZTRSM 产出 Inf，\n"
        "  连锁导致 ZPOTRF 的 INFO=2、ZCPOSV 退回双精度后直接 RETURN，\n"
        "  zctest 的 80 个检查全报 2/EPS。\n"
        f"  实测 r={_val(got.stdout, 'c16_big_r')} i={_val(got.stdout, 'c16_big_i')}\n"
        + got.stdout)

    rr, ri = _f(got.stdout, "c16_big_r"), _f(got.stdout, "c16_big_i")
    er, ei = 5.053999628448695e145, -2.687185826925803e145
    assert abs(rr - er) <= 1e-15 * abs(er), (
        f"实部应为 {er!r}（参考实现逐位取值），实测 {rr!r}\n" + got.stdout)
    assert abs(ri - ei) <= 1e-15 * abs(ei), (
        f"虚部应为 {ei!r}（参考实现逐位取值），实测 {ri!r}\n" + got.stdout)


def test_ordinary_division_stays_exact(tmp_path):
    """回归：(1+i)/(1-i) = i，修法不能把普通情形改坏。"""
    got = _run(tmp_path)
    assert abs(_f(got.stdout, "c16_unit_r")) < 1e-15, (
        f"实部应为 0，实测 {_val(got.stdout, 'c16_unit_r')}\n" + got.stdout)
    assert abs(_f(got.stdout, "c16_unit_i") - 1.0) < 1e-15, (
        f"虚部应为 1，实测 {_val(got.stdout, 'c16_unit_i')}\n" + got.stdout)


def test_single_precision_same_shape(tmp_path):
    """红线：COMPLEX（单精度）同型 —— (5.2E37,-4.6E37)/(1.7E37,0) 必须有限。

    单精度的中间积更容易溢出（float 上限 3.4E38），所以这里先按 double
    算再窄化；修法必须同时覆盖 c8。
    """
    got = _run(tmp_path)
    assert _val(got.stdout, "c8_big_finite") == "1", (
        "COMPLEX 除法的中间积溢出成 Inf\n" + got.stdout)


def test_huge_denominator_and_real_over_complex(tmp_path):
    """红线：分母两个分量都是 1E200 时，分母自身的平方会先溢出。

    断言**数值**而不是"有限"：`d = 1E400 = inf` 时朴素公式给 `1/inf = 0`，
    0 是有限的 —— 只查 `isfinite` 会假通过。
    `1/(1E200+1E200i) = 5E-201 - 5E-201i`。

    以及 `REAL / COMPLEX` 这条镜像路径（`operator/(f2c_r8, f2c_c16)`），
    它有一份**独立**的朴素实现，必须一起修。
    """
    got = _run(tmp_path)
    rr = _f(got.stdout, "c16_bigden_r")
    assert abs(rr - 5.0e-201) < 1e-206, (
        f"1/(1E200+1E200i) 的实部应为 5E-201，实测 {rr!r}。\n"
        "  0 说明分母的 b.r*b.r + b.i*b.i 先溢出成 inf，再 1/inf = 0。\n"
        "  只查 isfinite 会假通过。\n" + got.stdout)
    ri = _f(got.stdout, "c16_bigden_i")
    assert abs(ri - (-5.0e-201)) < 1e-206, (
        f"虚部应为 -5E-201，实测 {ri!r}\n" + got.stdout)

    rz = _f(got.stdout, "c16_rslashz_r")
    assert abs(rz - 5.0e-201) < 1e-206, (
        "REAL / COMPLEX 的镜像实现没修（operator/(f2c_r8, f2c_c16)）—— "
        f"实部应为 5E-201，实测 {rz!r}\n" + got.stdout)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
