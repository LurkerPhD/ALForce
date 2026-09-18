"""本单元自己的 kind PARAMETER 必须能被解析 —— 作用域是内层优先。

### 语料事实（`ddmd`/`zdmd` 的 `free(): invalid pointer`）

`benchmarks/lapack/TESTING/EIG/dchkdmd.f90`：

```fortran
      PROGRAM DMD_TEST
      use iso_fortran_env, only: real64
      IMPLICIT NONE
      integer, parameter :: WP = real64
      REAL(KIND=WP), ALLOCATABLE, DIMENSION(:) :: DA, DL, DR
```

`eval_kind_constant` **只查 global 作用域**（`gs.lookup_global(name)`），而一个
程序单元自己声明的 PARAMETER 在**当前单元**作用域里 —— 于是 `WP` 查不到，
`DA`/`DL`/`DR` 停在 `f2c_r4`（正确是 `f2c_r8`）。

后果是**堆越界写**：`DLATM1` 按 `DOUBLE PRECISION` 往 4 字节分配里写 8 字节。
valgrind 实测：

```
Invalid write of size 8
   at dlatm1_ → dlatmr_ → MAIN__
Address 0 bytes after a block of size 40 alloc'd
   at f2c::arr<float,1>::resize(int)
```

损坏在之后任意一次 `free()` 才暴露 —— 表现为 `dtrevc3_` 里的
`free(): invalid pointer`，即 `ddmd`/`zdmd` 两个 ctest 用例（×2 变体）失败。

**为什么用 `use iso_fortran_env, only: real64`**：这样 `WP` 的值是
`HirVariable('real64')`，走的是 `intrinsic_module_kind` 那条既有通路，
把本缺陷与"`KIND()` 不折叠"（R71）分开钉住。

本文件断言：
1. 单元本地 PARAMETER 作 kind 选择器 → 正确的 8 字节宽度；
2. 反向红线：本地 PARAMETER **遮蔽** 同名的 USE 导入常量（Fortran 语义）。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# dchkdmd.f90 的形态。
_LOCAL = """\
program p
  use iso_fortran_env, only: real64
  implicit none
  integer, parameter :: wp = real64
  real(kind=wp), allocatable, dimension(:) :: da
  allocate(da(3))
  da(1) = 1.0_wp
  print *, da(1)
end program
"""

# 反向红线：本地 `wp` 遮蔽模块里的 `wp`。模块给 real32，本地给 real64 ——
# Fortran 取内层，所以应为 8 字节。
_SHADOW = """\
module m
  use iso_fortran_env, only: real32
  integer, parameter :: wp = real32
end module m
program p
  use m, only: wp
  use iso_fortran_env, only: real64
  implicit none
  integer, parameter :: wp = real64
  real(kind=wp) :: x
  x = 1.0_wp
  print *, x
end program
"""


def _convert(tmp_path: Path, text: str, name: str) -> str:
    src = tmp_path / "src"
    src.mkdir(parents=True, exist_ok=True)
    (src / f"{name}.f90").write_text(text)
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(src), "-o", str(out)],
        capture_output=True, text=True, timeout=900)
    cpps = list(out.glob(f"{name}.cpp"))
    assert cpps, (r.stdout or "")[-1500:] + (r.stderr or "")[-800:]
    return cpps[0].read_text()


def _body(text: str) -> str:
    return "\n".join(ln for ln in text.splitlines()
                     if not ln.lstrip().startswith("//"))


def test_a_local_kind_parameter_resolves(tmp_path):
    """红线：`integer, parameter :: wp = real64` + `real(kind=wp)` → 8 字节。

    停在 `f2c_r4` 就是堆越界写的根：`DLATM1` 按 double 写 4 字节分配，
    之后任意一次 `free()` 崩（实测 `free(): invalid pointer`）。
    """
    body = _body(_convert(tmp_path, _LOCAL, "localkind"))
    assert "f2c_r4" not in body, (
        "单元本地的 PARAMETER 作 kind 选择器没被解析 —— 仍是标志默认宽度，"
        "`DLATM1` 会按 double 写进 4 字节分配：\n" + body)
    assert "f2c_r8" in body, body


def test_a_local_parameter_shadows_an_imported_one(tmp_path):
    """反向红线：内层 PARAMETER 必须遮蔽同名的 USE 导入（Fortran 作用域）。"""
    body = _body(_convert(tmp_path, _SHADOW, "shadow"))
    assert "f2c_r8" in body, (
        "本地 `wp = real64` 应遮蔽模块里的 `wp = real32`：\n" + body)
    assert "f2c_r4" not in body, (
        "取了外层（模块）的值 —— 作用域顺序反了：\n" + body)


# ── R75: 同名单元共存时，kind 必须取自**该单元自己**的声明 ──────────

# LAPACK 在一个目录里放四个同名程序：TESTING/EIG/{d,s,c,z}chkdmd.f90 都是
# `PROGRAM DMD_TEST`，各自声明 `WP`（s/c = real32，d/z = real64）。
# `gs.set_current_unit(hu.name.lower())` 按**名字**索引作用域，四个同名单元
# 于是互相覆盖 —— dchkdmd 的 `REAL(KIND=WP)` 会拿到兄弟单元的 real32。
_SIBLING_TEMPLATE = """\
      PROGRAM DMD_TEST
      use iso_fortran_env, only: {kind}
      IMPLICIT NONE
      integer, parameter :: WP = {kind}
      REAL(KIND=WP), ALLOCATABLE, DIMENSION(:) :: DA
      ALLOCATE(DA(2))
      DA(1) = 1.0_WP
      WRITE(6,*) DA(1)
      END
"""


def test_same_named_units_keep_their_own_kind(tmp_path):
    """红线：四个同名 `PROGRAM DMD_TEST` 放在一起，各自用自己的 `WP`。

    单独转 `dchkdmd.f90` 是对的（f2c_r8），**一起转就退化成 f2c_r4** ——
    因为作用域按单元名索引，sibling 的 `WP = real32` 把你的顶掉了。
    这正是 `ddmd`/`zdmd` 堆越界写（`free(): invalid pointer`）的根因。
    """
    src = tmp_path / "src"
    src.mkdir(parents=True, exist_ok=True)
    want = {"d": "real64", "z": "real64", "s": "real32", "c": "real32"}
    for tag, k in want.items():
        (src / f"{tag}chkdmd.f90").write_text(
            _SIBLING_TEMPLATE.format(kind=k))
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(src), "-o", str(out)],
        capture_output=True, text=True, timeout=1800)
    assert r.returncode == 0, (r.stdout or "")[-1500:] + (r.stderr or "")[-800:]
    for tag, k in want.items():
        cpp = out / f"{tag}chkdmd.cpp"
        assert cpp.exists(), f"{tag}chkdmd.cpp 没生成"
        body = _body(cpp.read_text())
        expect = "f2c_r8" if k == "real64" else "f2c_r4"
        other = "f2c_r4" if expect == "f2c_r8" else "f2c_r8"
        assert expect in body, (
            f"{tag}chkdmd 的 WP = {k}，`DA` 应为 {expect}：\n" + body)
        assert other not in body, (
            f"{tag}chkdmd 拿到了兄弟单元的宽度（{other}）—— "
            f"作用域被同名单元覆盖了：\n" + body)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
