"""`ABS(complex)` 不许在中间量溢出 —— 与 Fortran 的 hypot 语义一致。

语料事实（edd 门禁 TEST 5，`ced` 的 CES 段 326/3750 失败、并最终把输入读穿）：

`benchmarks/lapack/SRC/cgees.f` 用 `CLANGE( 'M', ... )` 取矩阵最大元素作为
`ANRM`，再据此决定缩放：

```fortran
anrm = CLANGE( 'M', n, n, a, lda, dum )
if( anrm > bignum ) then
   scalea = .true.;  cscale = bignum
end if
if( scalea ) CALL CLASCL( 'G', 0, 0, anrm, cscale, n, n, a, lda, ierr )
...
if( scalea ) then
   CALL CLASCL( 'U', 0, 0, cscale, anrm, n, n, a, lda, ierr )
   CALL CCOPY( n, a, lda+1, w, 1 )     ← W 由回缩后的对角线填
end if
```

矩阵类型 7 在 `N=1` 时的元素是 `OVFL*ULP = 1.01412048E31`。运行期的
`f2c::abs(complex)` 写成

```cpp
inline f2c_r4 abs_complex(const f2c_c8& z) { return std::sqrt(z.r*z.r + z.i*z.i); }
```

—— `1.014e31² = 1.03e62` **超出 f2c_r4 量程（max 3.4e38）→ inf**。于是：

```
anrm = inf
  → scalea = .true., cscale = bignum = 1.0995e12
  → CLASCL('G', cfrom=inf, cto=1.0995e12)
       cfromc = inf; cfrom1 = inf*smlnum = inf == cfromc
       → mul = ctoc/cfromc = 1.0995e12 / inf = 0
       → A *= 0                                ← 矩阵被清空
  → 回缩 CLASCL('U', cfrom=1.0995e12, cto=inf) 在 A≡0 上不发生
  → CCOPY 填 W:  W(1) = A(1,1) = 0
```

而 `H` 已被上面的 `= A*0` 清成 0、随后 `CHSEQR` 在 0 矩阵上产生 **NaN**
（`SDIM` 与 `W` 对不上也源于此），于是 test 4/5/6 报 `NaN != NaN`（恒真）。

gfortran 实测（本文件即按此断言）：

```
ABS(CMPLX(1.01412048E31, 0.0E0))  =  1.01412048E+31     ← 不溢出
ABS(CMPLX(3.0E0, 4.0E0))          =  5.0
ABS(CMPLX(1.0E30, 1.0E30))        =  1.41421351E+30
```

修法是让模长按 Fortran 语义计算（`hypot`，按最大分量归一化），
而不是手写 `sqrt(r*r + i*i)`。

本文件断言：
1. 巨大单分量不溢出（c8/c16 各一条）；
2. 常规值仍精确（回归）；
3. 极大双分量不溢出。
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
    // 1. 单分量巨大 —— c8 / c16
    f2c_c8  z8  = {1.01412048E31f, 0.0f};
    f2c_c16 z16 = {1.0E300, 0.0};
    std::printf("c8_huge=%.8E\n",  (double)f2c::abs(z8));
    std::printf("c16_huge=%.16E\n", f2c::abs(z16));

    // 2. 常规值必须精确（回归）
    f2c_c8  z34 = {3.0f, 4.0f};
    std::printf("c8_34=%.6f\n", (double)f2c::abs(z34));

    // 3. 双分量同大
    f2c_c8  zbig = {1.0E30f, 1.0E30f};
    std::printf("c8_1e30=%.8E\n", (double)f2c::abs(zbig));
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


def _val(out: str, key: str) -> float:
    for line in out.splitlines():
        if line.startswith(key + "="):
            return float(line.split("=", 1)[1])
    raise AssertionError(f"{key} 没打印：\n{out}")


def test_huge_single_component_does_not_overflow(tmp_path):
    """红线：`ABS` 不许在中间量溢出。gfortran 给 1.01412048E31，不是 inf。

    这正是 cgees 的 ANRM 路径：inf 会让 CLASCL 用 `mul = cto/inf = 0`
    把整个矩阵清零，回缩时 `0 * inf = NaN`，最终 W 与 H 对角线不一致。
    """
    got = _run(tmp_path)
    v8 = _val(got.stdout, "c8_huge")
    assert v8 != float("inf"), (
        "f2c::abs(complex) 在 1.014e31 上溢出了 —— Fortran 的 ABS 用 hypot，"
        "不会中间溢出。\n" + got.stdout)
    assert abs(v8 - 1.01412048e31) <= 1e24, (
        f"c8 巨大单分量的模应为 1.01412048E31，实测 {v8!r}\n" + got.stdout)

    v16 = _val(got.stdout, "c16_huge")
    assert v16 != float("inf"), (
        "f2c::abs(complex*16) 在 1.0e300 上溢出了\n" + got.stdout)
    assert abs(v16 - 1.0e300) <= 1e288, (
        f"c16 巨大单分量的模应为 1.0E300，实测 {v16!r}\n" + got.stdout)


def test_ordinary_values_stay_exact(tmp_path):
    """回归：常规值必须仍然精确（修法不能把普通情形改坏）。"""
    got = _run(tmp_path)
    assert abs(_val(got.stdout, "c8_34") - 5.0) < 1e-5, (
        f"ABS(3,4) 应为 5，实测 {_val(got.stdout, 'c8_34')!r}\n" + got.stdout)


def test_two_huge_components_do_not_overflow(tmp_path):
    """红线：两个分量同时巨大（1e30,1e30）→ 1.41421351E30，不是 inf。"""
    got = _run(tmp_path)
    v = _val(got.stdout, "c8_1e30")
    assert v != float("inf"), (
        "双分量同为 1e30 时模长溢出 —— hypot 语义下不应发生\n" + got.stdout)
    assert abs(v - 1.41421351e30) <= 1e24, (
        f"应为 1.41421351E30，实测 {v!r}\n" + got.stdout)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
