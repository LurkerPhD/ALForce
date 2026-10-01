"""`MAXVAL`/`MINVAL` 对**零长数组**必须返回 ±huge，不是解引用 nullptr。

语料事实（edd 门禁 TEST 5，`se2` 组 SIGABRT / `svd` 组 SIGSEGV）：

`build_lapack/curr/src_overlay/SRC/sbdsvdx.cpp:326`（源 `sbdsvdx.f:606`）:

```fortran
                  EMIN = ABS( MAXVAL( S( ISBEG:ISBEG+NSL-1 ) ) )
```

`NSL` 可以是 **0**（`SSTEVX` 在区间内没有特征值时合法返回 `NSL=0`），
此时 `S(2:1)` 是**合法空切片**。Fortran 语义：`MAXVAL` 对零长数组返回
`-HUGE()`。而运行期实现是

```cpp
// src/runtime/array_intrinsics_v2.h:87
T m = a.data()[0]; for (int i = 1; ...) ...
```

`capacity()==0` 时 `data()` 是 `nullptr`，`[0]` 直接段错误。
实测 `empty slice: capacity=0 data=(nil) → SIGSEGV (EXIT=139)`。

本文件断言：
1. **零长返回 ±huge**：`MAXVAL` 空数组 = `-HUGE`、`MINVAL` 空数组 = `+HUGE`
   （与 gfortran 实测一致）；
2. **反向红线**：非空数组的 `MAXVAL`/`MINVAL` 结果不许被改坏；
3. **真实语料形状**：`S(2:1)` 这种 `l > u` 的切片确实产出空数组 —— 前提成立。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INC = ROOT / "src"

PROG = r"""
#include "runtime/common.h"
#include <cstdio>
#include <limits>

int main() {
    // 零长数组：模拟 S(2:1) —— 用 f2c::arr 建一个长度为 0 的视图。
    f2c::arr<f2c_r4> empty(0);
    std::printf("cap=%d\n", (int)empty.capacity());
    std::printf("data_null=%d\n", (int)(empty.data() == nullptr));
    // 这两行在修复前会段错误。
    f2c_r4 mx = f2c::maxval(empty);
    f2c_r4 mn = f2c::minval(empty);
    std::printf("maxval=%.9g\n", (double)mx);
    std::printf("minval=%.9g\n", (double)mn);
    std::printf("huge=%.9g\n", (double)std::numeric_limits<f2c_r4>::max());

    // 反向红线：非空数组照常。
    f2c::arr<f2c_r4> a(3);
    a(1) = 2.0f; a(2) = -1.0f; a(3) = 5.0f;
    std::printf("a_max=%.9g\n", (double)f2c::maxval(a));
    std::printf("a_min=%.9g\n", (double)f2c::minval(a));
    return 0;
}
"""


def _build_and_run(tmp_path: Path):
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    cpp = tmp_path / "p.cpp"
    cpp.write_text(PROG)
    exe = tmp_path / "p"
    r = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(RUNTIME_INC), str(cpp),
         "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, "探针没编过：\n" + r.stderr[:2000]
    return subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)


def _vals(stdout: str) -> dict:
    return dict(ln.split("=", 1) for ln in stdout.splitlines() if "=" in ln)


def test_zero_length_maxval_minval_return_huge(tmp_path):
    """红线：零长数组的 MAXVAL/MINVAL 必须返回 ±huge，不是段错误。

    Fortran 语义（F2018 16.9.122/16.9.124）：零长数组的 `MAXVAL` 返回
    `-HUGE(ARRAY)`、`MINVAL` 返回 `HUGE(ARRAY)` —— 这是**定义好的**值，
    `sbdsvdx.f` 正是靠它（`EMIN = ABS(MAXVAL(S(ISBEG:ISBEG+NSL-1)))`，
    `NSL=0` 时为空）才不炸。
    """
    got = _build_and_run(tmp_path)
    assert got.returncode == 0, (
        f"探针段错误（退出码 {got.returncode}）—— 零长数组的 maxval/minval "
        f"解引用了 nullptr:\n{got.stderr[:600]}")
    out = _vals(got.stdout)

    assert out.get("cap") == "0", f"前提不成立，切片不是空的：{out}"
    huge = float(out["huge"])
    assert float(out["maxval"]) == -huge, (
        f"零长数组的 MAXVAL 应是 -HUGE（{ -huge }），实测 {out.get('maxval')}")
    assert float(out["minval"]) == huge, (
        f"零长数组的 MINVAL 应是 +HUGE（{ huge }），实测 {out.get('minval')}")


def test_nonempty_maxval_minval_unchanged(tmp_path):
    """反向红线：非空数组不许被改坏。"""
    got = _build_and_run(tmp_path)
    if got.returncode != 0:
        pytest.fail(f"探针段错误，先修零长分支：{got.stderr[:400]}")
    out = _vals(got.stdout)
    assert out.get("a_max") == "5", f"{out.get('a_max')!r}"
    assert out.get("a_min") == "-1", f"{out.get('a_min')!r}"
