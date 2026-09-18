"""USE 重命名的 kind 别名必须解析到正确的字宽（LAPACK `la_constants` 形态）。

### 语料事实（`dbb`/`dsb`/`svd` 全族从最小用例就失败）

`benchmarks/lapack/SRC/la_constants.f90`：

```fortran
    integer, parameter :: sp = kind(1.0)
    integer, parameter :: dp = kind(1.d0)
```

`benchmarks/lapack/SRC/dlartg.f90`：

```fortran
subroutine DLARTG( f, g, c, s, r )
   use LA_CONSTANTS, &
   only: wp=>dp, zero=>dzero, half=>dhalf, one=>done, ...
   real(wp) :: c, f, g, r, s
```

解析器把 `Declaration.kind_name` 记成**重命名后的局部名 `wp`**，而**别名从来不是
符号**，所以符号表里查不到 → 声明停在标志默认宽度 **`f2c_r4`**（正确是 `f2c_r8`）。

后果是**接口截断**而非精度漂移：`DLARTG` 的 5 个形参按 4 字节编译，调用方在 XMM
里传 double，被调方只读低 32 位 —— 实测 `DLARTG(2.0,3.0)` 返回 `c=5.26e-315, s=0,
r=0`。于是 `DGBBRD`/`DSBTRD` 给出 `D=0`，`DORT01` 的 `|1-0|=1` →
`RESID = 1/ULP = 0.225E+16`（ULPINV 哨兵）→ `dbb` 1046/3000、`dsb` 253/625。

### 两处都要修，缺一不可（本文件分别钉住）

1. **别名**：`kind_resolution` 必须把 `wp` 解引用成模块里的原名 `dp` —— 仓库
   已有这条真源（`ctx.module_rename_map`，`ModuleUsePass` 填、`ExprTypeResolutionPass`
   已在读），只是 kind 解析这条路没接。
2. **`KIND()` 常量折叠**：`dp = kind(1.d0)` 的值是 `HirFunctionCall`，而
   `eval_kind_constant` 完全没有 call 分支 → 拿到符号也求不出值。
   （注意 `args` 里是 `HirCallArg` 包装，真正的表达式在 `.expr`。）

只修 1 会得到 `name='dp' -> None`：**符号找到了但值求不出**，仍然是 `f2c_r4`。
本文件因此同时断言"别名被解引用"和"值被折出来"。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 与语料同形：模块用 KIND(字面量) 定义 kind 参数，使用方用 ONLY 重命名。
_MODULE = """\
module LA_CONSTANTS
  use iso_fortran_env
  integer, parameter :: sp = kind(1.0)
  integer, parameter :: dp = kind(1.d0)
  real(dp), parameter :: dzero = 0.0_dp
end module LA_CONSTANTS
"""

_USER = """\
subroutine S(A, B, C)
  use LA_CONSTANTS, only: wp=>dp, zero=>dzero
  real(wp) :: A, B, C, T
  T = zero
  C = A + B + T
end subroutine S
"""


def _convert(tmp_path: Path) -> str:
    src = tmp_path / "src"
    src.mkdir(parents=True, exist_ok=True)
    (src / "la_constants.f90").write_text(_MODULE)
    (src / "usealias.f90").write_text(_USER)
    out = tmp_path / "out"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(src), "-o", str(out)],
        capture_output=True, text=True, timeout=900)
    cpps = list(out.glob("usealias.cpp"))
    assert cpps, (r.stdout or "")[-1500:] + (r.stderr or "")[-800:]
    return cpps[0].read_text()


def _body(text: str) -> str:
    return "\n".join(ln for ln in text.splitlines()
                     if not ln.lstrip().startswith("//"))


def test_a_renamed_kind_alias_resolves_to_its_original(tmp_path):
    """红线：`wp=>dp` 且 `dp = kind(1.d0)` → 形参必须是 8 字节。

    别名不解析、或 `KIND()` 不折叠，两者任一未修都会让这里停在 `f2c_r4`。
    """
    body = _body(_convert(tmp_path))
    assert "f2c_r4" not in body, (
        "`real(wp)` 里 `wp=>dp`、`dp = kind(1.d0)` 应为 f2c_r8，"
        "却仍是 f2c_r4 —— 调用方传 double、被调方只读低 32 位（接口截断）：\n"
        + body)
    assert "f2c_r8" in body, body


def test_the_alias_is_dereferenced_not_merely_absent(tmp_path):
    """反向红线：不许留下 `wp` 这个名字 —— 别名从来不是符号。

    如果只是把解析失败"跳过"（保持默认宽度），`wp` 就不会出现在输出里，
    上一条测试也可能因为别的路径而"碰巧"变绿；这里钉住**确实解引用了**。
    """
    body = _body(_convert(tmp_path))
    for leaked in ("wp", "kind("):
        assert leaked not in body.replace("f2c_r8", ""), (
            f"`{leaked}` 漏进了生成代码 —— 别名应被解引用成原名、"
            f"KIND() 应被折叠成字宽：\n" + body)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
