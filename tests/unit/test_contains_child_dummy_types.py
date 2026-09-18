"""模块的 contains 子程序，其哑元类型必须取自**自己**的声明。

### 语料事实（edd 门禁 TEST 5：`dgd`/`zgd` 各 25×2 + `?test_rfp` 共 12 处）

`SRC/la_xisnan.F90` 的 `LA_XISNAN` 模块里，**同一个 USEd 名字 `wp` 被
重命名成两种不同的 kind**：

```fortran
module LA_XISNAN
   logical function SISNAN( x )
   use LA_CONSTANTS, only: wp=>sp        ! 单精度
   real(wp) :: x
   SISNAN = SLAISNAN(x,x)
   contains
      logical function SLAISNAN( x, y )
      use LA_CONSTANTS, only: wp=>sp     ! 单精度
      real(wp) :: x, y
      SLAISNAN = ( x.ne.y )
      end function SLAISNAN
   end function SISNAN

   logical function DISNAN( x )
   use LA_CONSTANTS, only: wp=>dp        ! 双精度
   real(wp) :: x
   DISNAN = DLAISNAN(x,x)
   contains
      logical function DLAISNAN( x, y )
      use LA_CONSTANTS, only: wp=>dp     ! 双精度
      real(wp) :: x, y
      DLAISNAN = ( x.ne.y )
      end function DLAISNAN
   end function DISNAN
end module LA_XISNAN
```

我们生成的 `la_xisnan.cpp` 里，**三个子函数的哑元全是单精度**：

```cpp
auto dlaisnan = [&](void* _p_x, void* _p_y) -> f2c_l4 {
    f2c_r4& x = *static_cast<f2c_r4*>(_p_x);   // 应为 f2c_r8
    f2c_r4& y = *static_cast<f2c_r4*>(_p_y);   // 应为 f2c_r8
    _ret_dlaisnan_ = x != y;
    return _ret_dlaisnan_;
};
_ret_disnan_ = dlaisnan(f2c_arg(x), f2c_arg(x));   // 两个实参同一个地址！
```

两个独立错误：

1. **类型取自外层单元** —— `DISNAN` 自己的 `x` 解析成 `f2c_r8`（正确），
   而它的 contains 子 `DLAISNAN` 的参数却解析成 `f2c_r4`。
2. **两个实参同一个地址** —— Fortran 里两个形参是分开的哑元，
   生成码把同一块存储读两遍。

### 为什么是致命的

`DLAISNAN = ( x.ne.y )` 是**标准的 NaN 检测**：只有当两个实参是同一份 NaN 时
`x != y` 才为真（IEEE 里 NaN ≠ NaN）。两个实参同址 ⇒ `x != y` **恒为假**
⇒ `DISNAN` 对 NaN 永远返回 `.FALSE.`。

```
      gfortran 参考      我们
DISNAN(NaN)   T              F      ← 反了
```

`DISNAN` 是"这个数是不是 NaN"的谓词，被 `dlange`/`dlanhs`/`dgebal`/
`dlansf`/`zlanhf` 等广泛使用（`IF( VALUE.LT.TEMP .OR. DISNAN( TEMP ) )`）。
失效后：

- `?GGEVX` 的 DIF 检验（`ddrgvx.f` RESULT(4)）比值 ~1e2 → `dgd`/`zgd` 各 25×2
- `DLANSF`/`ZLANHF` 的 `NORM='F'` → `?test_rfp` 12 处

### 根因（转译器）

`src/passes/ast_to_hir.py:_convert_params` 建 `HirParam` 时**从不填
`cpp_type`**。于是 `_child_lambda_params`（`lower_to_cppir.py`）拿到的
`hp.cpp_type` 恒为 `None`，真正写进生成码的类型由
`finalize_params`（`unit_hir.py`）从 `ctx.call_arg_counts` **按子单元名查表**
得到 —— 而 `_unit_bodies`（`hir/call_counts.py`）只遍历 body、**不登记
contains 子单元的名字**，所以查表必然落空并命中别处同名的条目。

### 判据

F2018 19.4 / 10.1.11：contains 子程序是独立的作用域，其哑元的类型来自
**自己的声明**（含自己 USE 进来的东西），不继承宿主。`wp=>sp` / `wp=>dp`
只差一个字母，靠"看着像"是分不出来的 —— 必须让每个子单元的每个哑元都
从它自己的作用域解析。

本文件钉住：
1. 真语料形状：同一模块里两个 contains 子程序各 USE 不同 kind 的 `wp`；
2. 执行语义：用**输出**验证 NaN 检测真的有效（不是只看生成码形态）；
3. 反向红线：单精度那一支不许被改坏。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 复刻 la_xisnan.F90 的形状，但用独立的 sp/dp 常量（不依赖 LA_CONSTANTS 的
# 其他内容），并补一个"上层单元自己的哑元"作对照。
_PROBE_SRC = """\
module KIND_CONSTANTS
   integer, parameter :: sp = kind(1.e0)
   integer, parameter :: dp = kind(1.d0)
end module KIND_CONSTANTS

module XISNAN
   interface LA_ISNAN
      module procedure SISNAN
      module procedure DISNAN
   end interface
contains
   logical function SISNAN( x )
   use KIND_CONSTANTS, only: wp=>sp
   real(wp) :: x
   SISNAN = SLAISNAN(x,x)
   contains
      logical function SLAISNAN( x, y )
      use KIND_CONSTANTS, only: wp=>sp
      real(wp) :: x, y
      SLAISNAN = ( x.ne.y )
      end function SLAISNAN
   end function SISNAN

   logical function DISNAN( x )
   use KIND_CONSTANTS, only: wp=>dp
   real(wp) :: x
   DISNAN = DLAISNAN(x,x)
   contains
      logical function DLAISNAN( x, y )
      use KIND_CONSTANTS, only: wp=>dp
      real(wp) :: x, y
      DLAISNAN = ( x.ne.y )
      end function DLAISNAN
   end function DISNAN
end module XISNAN

PROGRAM P
  use XISNAN
  real :: r
  double precision :: d, nan_d, z0
  logical :: got_s, got_d, got_nan, got_zero
  r = 1.0
  d = 1.0d0
  z0 = 0.0d0
  nan_d = 0.0d0
  nan_d = nan_d / z0              ! NaN
  got_s    = LA_ISNAN( r )
  got_d    = LA_ISNAN( d )
  got_nan  = LA_ISNAN( nan_d )
  got_zero = LA_ISNAN( z0 )
  WRITE(*,'(A,L2)') ' SISNAN(1.0)   = ', got_s
  WRITE(*,'(A,L2)') ' DISNAN(1.0d0) = ', got_d
  WRITE(*,'(A,L2)') ' DISNAN(NaN)   = ', got_nan
  WRITE(*,'(A,L2)') ' DISNAN(0.0d0) = ', got_zero
END PROGRAM P
"""

_FILES = {"t.f90": _PROBE_SRC}

# gfortran 的答案：只有 NaN 是 T
_WANT = (" SISNAN(1.0)   =  F\n"
         " DISNAN(1.0d0) =  F\n"
         " DISNAN(NaN)   =  T\n"
         " DISNAN(0.0d0) =  F\n")


def _golden(tmp_path: Path) -> str:
    if shutil.which("gfortran") is None:
        pytest.skip("needs gfortran")
    for name, text in _FILES.items():
        (tmp_path / name).write_text(text)
    exe = tmp_path / "g"
    r = subprocess.run(
        ["gfortran", *[str(tmp_path / n) for n in _FILES], "-o", str(exe)],
        capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[:2000]
    return subprocess.run([str(exe)], capture_output=True, text=True,
                          timeout=60).stdout


def _run(tmp_path: Path) -> str:
    for name, text in _FILES.items():
        (tmp_path / name).write_text(text)
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         *[str(tmp_path / n) for n in _FILES], "--to-step", "transpile",
         "-o", str(out), "--quiet"],
        capture_output=True, text=True, timeout=1800)
    assert r.returncode == 0, (
        "转译失败：\n" + (r.stdout or "")[-3000:] + (r.stderr or "")[-3000:])
    cc = shutil.which("g++")
    if cc is None or shutil.which("gfortran") is None:
        pytest.skip("needs g++ and gfortran")
    exe = tmp_path / "a.out"
    b = subprocess.run(
        [cc, "-std=c++17", "-O1", "-I", str(ROOT / "src"), "-I", str(out),
         *[str(c) for c in sorted(out.rglob("*.cpp"))],
         "-o", str(exe), "-lgfortran", "-lstdc++"],
        capture_output=True, text=True, timeout=900)
    assert b.returncode == 0, "生成代码没编过：\n" + b.stderr[:2000]
    return subprocess.run([str(exe)], capture_output=True, text=True,
                          timeout=60).stdout


def test_contains_child_keeps_its_own_dummy_types(tmp_path):
    """红线：`DLAISNAN` 的两个哑元必须是双精度（`wp=>dp`）。

    这就是 `la_xisnan.F90`（`dgd`/`zgd` 与 `?test_rfp` 的共同根因）。
    """
    got = _run(tmp_path)
    want = _golden(tmp_path)
    assert want.strip(), "gfortran 参考自己没有输出（探针坏了）"
    assert got.strip(), "实测没有输出 —— 多半是段错误/异常退出，不是数值不符"
    assert got == want, (
        "contains 子程序的哑元类型被外层单元污染了：\n"
        f"  期望（gfortran）：\n{want}  实测（deepf2c）：\n{got}"
        "  常见原因：`_convert_params` 不填 HirParam.cpp_type，类型改由\n"
        "  `finalize_params` 按单元名查 call_arg_counts —— 而 contains 子\n"
        "  单元的名字从未被登记，于是查表落空并命中了外层单元。\n"
        "  `DISNAN(NaN)` 因此返回 .FALSE.（NaN 检测失效）。")


def test_relational_nan_probe_is_meanigful(tmp_path):
    """守卫：探针本身必须真的能区分（否则上面那条断言是空转）。"""
    want = _golden(tmp_path)
    assert want == _WANT, (
        "gfortran 参考的形状与预期不符 —— 探针没测到想测的东西：\n" + want)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
