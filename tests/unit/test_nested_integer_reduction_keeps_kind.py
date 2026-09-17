"""泛型归约内建（MAX/MIN）的**结果类型**必须在任意嵌套深度可读。

语料事实（eddK census，`SRC/cgedmd.cpp:182`，源码 `cgedmd.f90:680-683`）：

```fortran
MWRSDD = 2*MIN(M,N)*MIN(M,N)+2*MIN(M,N)+MAX(M,N)      ! 675：裸变量实参
MLWORK = MAX(MLWORK,MWRSDD)                           ! 676

MLRWRK = MAX( MLRWRK,  N +                            ! 680：MAX 是 MAX 的实参
         MAX( 5*MIN(M,N)*MIN(M,N)+7*MIN(M,N), &       ! 681
              5*MIN(M,N)*MIN(M,N)+5*MIN(M,N), &       ! 682
              2*MAX(M,N)*MIN(M,N) + 2*MIN(M,N)*MIN(M,N) + MIN(M,N) ) )  ! 683
```

发射结果**同一个文件里两种内建名并存**：

```cpp
mwrsdd = ... + f2c::max_int(m, n);              // 675，正确
mlrwrk = f2c::max_int(mlrwrk, n + f2c::max_double( ... , ... , ... ));
                                                 // 680，外层正确、内层错成 double
```

`error: call of overloaded 'max_int(f2c_i4&, f2c_r8)' is ambiguous` ——
`n + max_double(...)` 整条被推断成 `f2c_r8`，与 `f2c_i4&` 不匹配。

**根因是权威缺席，不是 lowering 判据错**：`ExprTypeResolutionPass._call_type`
对 `expr.is_intrinsic` **直接返回 None**（注释写明「result type lives in the
runtime/intrinsic domain (resolved during lowering)」）。而 lowering 的
`_type_directed_name` 恰恰要按实参的 `cpp_type` 选 max_int / max_double ——
于是：

* `MAX(M,N)` 的两个实参是**裸变量**，`cpp_type` 由 `_symbol_type` 填过 → 选对；
* `MAX(expr, expr, expr)` 的实参是**表达式**，而表达式若是内建调用就没有
  `cpp_type` → `_keys` 空 → 回落扁平表的 `f2c::max_double`。

**递归正好在嵌套处断掉**。修在权威上（`_call_type` 给归约内建发类型），
所有消费者一起受益 —— 而不是在 lowering 里再补一个类型推断。

本文件断言：**三种嵌套形状**都发射 `max_int`，且生成代码可编译。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# The three shapes, kept as separate fixtures so a failure names the shape.
# (name, body, the calls that MUST be emitted as the INTEGER helper)
SHAPES = [
    ("flat", "mwrsdd = 2*MIN(m,n)*MIN(m,n)+2*MIN(m,n)+MAX(m,n)",
     ["max_int(m, n)"],
     ["max_double", "min_double"]),
    ("nested_through_arith",
     "mlrwrk = MAX( mlrwrk, n + MAX( 5*MIN(m,n)*MIN(m,n)+7*MIN(m,n), "
     "2*MAX(m,n)*MIN(m,n) + 2*MIN(m,n)*MIN(m,n) + MIN(m,n) ) )",
     ["max_int(mlrwrk", "max_int(5 *", "max_int(m, n)"],
     ["max_double", "min_double"]),
    ("nested_direct",
     "k = MAX( MAX(m,n), MAX(n,m) )",
     ["max_int"],
     ["max_double"]),
]


def _src(text: str) -> str:
    return ("subroutine t( m, n, k, mwrsdd, mlrwrk )\n"
            "  implicit none\n"
            "  integer  m, n, k, mwrsdd, mlrwrk\n"
            "  " + text + "\n"
            "end subroutine\n")


@pytest.mark.parametrize("name,body,want,forbid", SHAPES,
                         ids=[s[0] for s in SHAPES])
def test_an_integer_reduction_keeps_the_integer_helper_when_nested(
        tmp_path, name, body, want, forbid):
    """INTEGER 的 MAX/MIN 在**任意嵌套**下都必须是 INTEGER 内建。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    src = tmp_path / "src" / "SRC"
    src.mkdir(parents=True)
    (src / "t.f90").write_text(_src(body))

    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(tmp_path / "src"), "-o", str(out)],
        capture_output=True, text=True, timeout=900)
    cpp = list(out.glob("**/t.cpp"))
    assert cpp, ("no t.cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-400:])
    text = cpp[0].read_text()
    body_line = "\n".join(ln for ln in text.splitlines()
                          if "=" in ln and ("max_" in ln or "min_" in ln))
    assert body_line, "the fixture must still exercise MAX/MIN:\n" + text[:800]

    for bad in forbid:
        assert bad not in body_line, (
            f"[{name}] INTEGER 的 MAX/MIN 发射成了浮点内建 `{bad}` —— "
            "整条表达式被推断成 f2c_r8，外层 max_int(i4, r8) 于是歧义 "
            "（cgedmd.cpp:182）。实参是表达式时必须仍能定出类型：\n"
            + body_line)
    for good in want:
        assert good in body_line, (
            f"[{name}] 期望发射 `{good}`：\n" + body_line)

    rc = subprocess.run(
        ["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
         "-I", str(ROOT / "src"), str(cpp[0])],
        capture_output=True, text=True, timeout=900)
    assert rc.returncode == 0, f"[{name}] " + rc.stderr[:2000]


def test_a_real_reduction_is_not_dragged_to_integer():
    """反向红线：REAL/COMPLEX 的归约**不能**被改成整数内建。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    import tempfile
    src = Path(tempfile.mkdtemp()) / "src" / "SRC"
    src.mkdir(parents=True)
    (src / "t.f90").write_text(
        "subroutine t( x, y, r )\n"
        "  implicit none\n"
        "  real*8   x, y, r\n"
        "  r = MAX( x, y )\n"
        "end subroutine\n")
    out = Path(tempfile.mkdtemp()) / "out"
    subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(src.parent), "-o", str(out)],
        capture_output=True, text=True, timeout=900)
    cpp = list(out.glob("**/t.cpp"))
    assert cpp, "no t.cpp emitted"
    text = cpp[0].read_text()
    assert "max_double" in text, (
        "REAL*8 的 MAX 必须仍是 max_double：\n" + text[:800])
    assert "max_int" not in text, (
        "REAL*8 的 MAX 被拖成了整数内建：\n" + text[:800])


def test_the_reduction_set_is_derived_not_restated():
    """`REDUCTION_TYPE_INTRINSICS` 与 TYPE_DIRECTED_INTRINSICS 同源，防漂移。"""
    sys.path.insert(0, str(ROOT))
    from src.intrinsics import (REDUCTION_TYPE_INTRINSICS,
                                TYPE_DIRECTED_INTRINSICS)
    assert REDUCTION_TYPE_INTRINSICS == frozenset(TYPE_DIRECTED_INTRINSICS), (
        "两处各写一份集合就会漂移；REDUCTION_TYPE_INTRINSICS 必须由 "
        "TYPE_DIRECTED_INTRINSICS 导出。")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
