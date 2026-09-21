"""USE 重命名的 kind 别名必须按**定义它的模块**解析，不能按名字查全局表。

### 语料事实（MYSTRAN 540 个算例报 `ERROR 1612`）

`benchmarks/MYSTRAN/submodules/lapack/SRC/la_constants.f90:89`：

```fortran
   integer, parameter :: dp = kind(1.d0)          ! kind(1.d0) = 8
```

`benchmarks/MYSTRAN/Source/Modules/LSQ_MYSTRAN.f90:135`（**另一个模块，同名**）：

```fortran
INTEGER, PARAMETER           :: dp = SELECTED_REAL_KIND(12,60)
```

`benchmarks/MYSTRAN/submodules/lapack/SRC/dlartg.f90:111`：

```fortran
   use LA_CONSTANTS, &
   only: wp=>dp, zero=>dzero, half=>dhalf, one=>done, &
         safmin=>dsafmin, safmax=>dsafmax
   real(wp) :: c, f, g, r, s
```

`KindResolutionPass` 确实把 `wp` 解引用成 `dp`（`ctx.module_rename_map`），但
`eval_kind_constant` 拿到的是一个**只有名字**的 `HirVariable('dp')`，于是走
`gs.lookup_global('dp')` —— 一张**按名字键**的全局表。语料里 `dp` 有两个声明者，
表里只剩下一个（实测是 LSQ_MYSTRAN 的那个）：

    HirSymbol(name='dp', init_value=HirFunctionCall(name='selected_real_kind',
                                                     args=[12, 60]))

`eval_kind_constant` 只折叠 `KIND()`，没有 `SELECTED_REAL_KIND` 分支 → 返回
`None` → 声明停在标志默认宽度 **`f2c_r4`**（正确是 `f2c_r8`）。

后果是**接口截断**：`DLARTG` 的 5 个形参按 4 字节编译，调用方在 XMM 里传 double，
被调方只读低 32 位 —— 实测 `DLARTG(1.0, -1.0, c, s, r)` 返回 `c=5.26e-315, s=0,
r=0`（正确 `c=0.7071, s=-0.7071, r=1.4142`），`r=0` 让每次 Givens 旋转退化，
`dsteqr` 在 `d=(2,3,4), e=(1,1,0)` 上返回 `info=2`（不收敛）。

注意最小的两文件语料（只放 `la_constants.f90` + `dlartg.f90`）**转译正确**——
这不是灵异现象：两张表冲突时才暴露，说明缺的是"按模块键"这一半，而不是别名
解引用或 `KIND()` 折叠（那两条已在 `test_use_renamed_kind_alias.py` 里钉住）。

### 本文件钉住的规则

**一个别名必须携带它所来自的那个实体的字宽。** 别名两侧是互相独立的：局部名
决定"我用哪个名字"，USE 语句决定"这个名字来自哪个模块"，被引用的 PARAMETER 的
值只有那个模块自己说了算。因此断言用的是**同名的两个模块、不同的值**：
`wp=>dp` 必须取 `LA_CONSTANTS` 的 `dp`（8 字节），而不论全局表里 `dp` 是谁。

反向红线（不许过度加宽）：同一份语料里 `wp=>sp`（`sp = kind(1.e0)`）必须仍然是
单精度 —— 修复若靠"看到 `wp` 就 8 字节"过测试，这条会红。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 与语料同形：两个模块各声明一个同名的 kind 参数，值不同。
_PROVIDER = """\
module LA_CONSTANTS
  use iso_fortran_env
  integer, parameter :: sp = kind(1.e0)
  integer, parameter :: dp = kind(1.d0)
  real(dp), parameter :: dzero = 0.0_dp
  real(sp), parameter :: szero = 0.0_sp
end module LA_CONSTANTS
"""

# 语料里抢占全局表的那一个（LSQ_MYSTRAN.f90:135 的形态）。值取 kind(1.e0)=4，
# 这样"按名字取到它"直接表现为 f2c_r4 —— 即便它本身可折叠，也仍是错的宽度。
_POLLUTER = """\
module LSQ_MYSTRAN
  use iso_fortran_env
  integer, parameter :: dp = kind(1.e0)
end module LSQ_MYSTRAN
"""

# 双重精度使用方：wp=>dp 取自 LA_CONSTANTS。
_DOUBLE_USER = """\
subroutine USEDOUBLE(A, B, C)
  use LA_CONSTANTS, only: wp=>dp, zero=>dzero
  real(wp) :: A, B, C, T
  T = zero
  C = A + B + T
end subroutine USEDOUBLE
"""

# 单精度使用方：wp=>sp 取自同一个模块 —— 修复不许把它也加宽。
_SINGLE_USER = """\
subroutine USESINGLE(A, B, C)
  use LA_CONSTANTS, only: wp=>sp, zero=>szero
  real(wp) :: A, B, C, T
  T = zero
  C = A + B + T
end subroutine USESINGLE
"""


def _convert(tmp_path: Path) -> dict:
    src = tmp_path / "src"
    src.mkdir(parents=True, exist_ok=True)
    # 抢占全局表的那个模块先落地：全局符号表是**先写者胜**（`_record_module_var`
    # 只在名字不存在时 `declare_global`），语料里 `dp` 的全局项就是这样被
    # LSQ_MYSTRAN 占住的（实测）。文件名与写入顺序都让它排在最前，测试才是确定的。
    (src / "00_lsq_mystran.f90").write_text(_POLLUTER)
    (src / "la_constants.f90").write_text(_PROVIDER)
    (src / "usedouble.f90").write_text(_DOUBLE_USER)
    (src / "usesingle.f90").write_text(_SINGLE_USER)
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(src), "-o", str(out)],
        capture_output=True, text=True, timeout=900)
    texts = {}
    for stem in ("usedouble", "usesingle"):
        cpps = list(out.glob(f"{stem}.cpp"))
        assert cpps, (r.stdout or "")[-1500:] + (r.stderr or "")[-800:]
        texts[stem] = cpps[0].read_text()
    return texts


def _body(text: str) -> str:
    return "\n".join(ln for ln in text.splitlines()
                     if not ln.lstrip().startswith("//"))


def test_a_rename_takes_the_kind_of_the_module_it_came_from(tmp_path):
    """红线：`wp=>dp` 取自 LA_CONSTANTS（`dp = kind(1.d0)`）→ 必须是 8 字节。

    全局表里同名的 `dp` 属于另一个模块，按名字取会拿到 4 字节。
    """
    body = _body(_convert(tmp_path)["usedouble"])
    assert "f2c_r4" not in body, (
        "`wp=>dp` 应按 LA_CONSTANTS 的 `dp = kind(1.d0)` 取 8 字节，"
        "却仍是 f2c_r4 —— 名字键的全局表把另一个模块的同名 `dp` 给了它：\n"
        + body)
    assert "f2c_r8" in body, body


def test_a_single_precision_alias_is_not_widened(tmp_path):
    """反向红线：`wp=>sp`（`sp = kind(1.e0)`）必须保持单精度。

    "看到 wp 就 8 字节"式的修复会在这里变红。
    """
    body = _body(_convert(tmp_path)["usesingle"])
    assert "f2c_r8" not in body, (
        "`wp=>sp` 被加宽成 f2c_r8 —— 别名必须携带它所来自的那个实体的字宽：\n"
        + body)
    assert "f2c_r4" in body, body


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
