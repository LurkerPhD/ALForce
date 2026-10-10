"""USE-rename 的别名不能被同名符号遮蔽掉。

语料事实（eddK census，`SRC/zlartg.cpp:38`，源码 `zlartg.f90:117,148`）：

```fortran
use LA_CONSTANTS, &
only: wp=>dp, zero=>dzero, one=>done, two=>dtwo, czero=>zzero, &   ! 117
      safmin=>dsafmin, safmax=>dsafmax
...
if( g == czero ) then                                              ! 148
```

发射成裸标识符 `zzero`（模块原名），既无声明也不可见：

```
error: 'zzero' was not declared in this scope; did you mean 'bzero'?
```

**触发条件是 `only:` 子句**（受控差分实测）：

| 变体 | 发射 |
|---|---|
| `use LA_CONSTANTS, only: czero=>zzero` | **`zzero`**（裸名）← bug |
| `use LA_CONSTANTS`（无 only） | `f2c_c16{0.0, 0.0}`（正确内联） |

**根因链**（逐层实测，非推断）：

1. `la_constants.f90` **同时**定义 `czero = complex(sp)`（`f2c_c8`）与
   `zzero = complex(dp)`（`f2c_c16`）—— 同名不同 kind 的两个常量。
2. `external_module_use` 表**是正确的**：实测
   `('f002','zlartg') -> {'czero': {name:'zzero', is_parameter:True,
   init_value:'f2c_c16{0.0, 0.0}'}}` —— 键是**本地名** `czero`，
   `name` 是**模块原名** `zzero`。
3. 但 `_external_module_var_info_shadowed` 的遮蔽规则解析
   `symbols.lookup('czero')` 时，拿到的是单元作用域里那个**指向模块
   `czero`（sp, `f2c_c8`）的错误符号**（该名字根本不在 ONLY 列表里、
   不该被导入），它 `is_parameter=True`，于是第 3 关判定"被本地实体遮蔽"
   → 返回 None → 退化裸名。
4. case a 的两次身份比对（`lookup_in_unit(module, name)` /
   `lookup_global(name)`）查的都是**原名 `zzero`**，无从证明本地别名
   `czero` 就是这条导入。

**修法**：别名在导入记录里就已经自证身份 —— 记录存模块原名，与本地键
不符即"这是 rename 别名"。而**别名不可能被本地声明遮蔽**（它只存在于
ONLY 列表里），所以遮蔽规则对别名不适用。

**这是 R12 家族**：名字解析到了别处的同名物。区别是这里触发它的是
「本单元作用域里存在一个同名的、未被导入的模块常量」。

本文件断言三件事：
1. **机理**：别名必须解析到**被导入那个**（按 kind 可辨：`f2c_c16`）；
2. **同一形状的夹具**（原来转译的是 git-ignored 的
   ``benchmarks/lapack/SRC/zlartg.f90``）：`zlartg` 那份**多别名**
   `use ..., only: wp=>dp, zero=>dzero, ..., czero=>zzero, ...` 转换后
   不出现裸 `zzero`，并且编译通过；
3. **反向红线**：**非**别名的导入仍要接受遮蔽规则（本地同名声明胜出）。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# The module mirrors the real LA_CONSTANTS shape: constants whose names collide
# across kinds, so an alias points at the one the ONLY list actually names.
_MOD = """\
module MC
   integer, parameter :: sp = kind(1.0e0)
   integer, parameter :: dp = kind(1.0d0)
   real(sp),    parameter :: rzero = 0.0_sp
   real(dp),    parameter :: dzero = 0.0_dp
   real(dp),    parameter :: done  = 1.0_dp
   real(dp),    parameter :: dtwo  = 2.0_dp
   complex(sp), parameter :: czero = (0.0_sp, 0.0_sp)
   complex(dp), parameter :: zzero = (0.0_dp, 0.0_dp)
   real(dp),    parameter :: dsafmin = 2.2250738585072014e-308_dp
   real(dp),    parameter :: dsafmax = 8.988465674311579e+307_dp
end module MC
"""

# `zlartg.f90:117-118` 的那份 ONLY 列表，逐字搬过来。
_ZLARTG_SRC = """\
subroutine u( f, g, c, s, r )
   use MC, only: wp=>dp, zero=>dzero, one=>done, two=>dtwo, &
                 czero=>zzero, safmin=>dsafmin, safmax=>dsafmax
   implicit none
   complex(wp) :: f, g, c, s, r
   if( g == czero ) then
      c = one
      s = zero
   end if
   r = f + two
   if( abs( f ) < safmin .or. abs( g ) > safmax ) c = s
end subroutine u
"""


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 900)
    return subprocess.run(cmd, **kw)


def _convert(tmp_path, files):
    src = tmp_path / "src" / "SRC"
    src.mkdir(parents=True)
    for rel, text in files.items():
        (src / rel).write_text(text)
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(tmp_path / "src"), "-o", str(out)])
    return out, r


def _compile(out, name):
    cpp = list(out.glob(f"**/{name}.cpp"))
    assert cpp, (f"no {name}.cpp emitted:\n")
    return _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
                 "-I", str(ROOT / "src"), str(cpp[0])]), cpp[0]


def test_a_renamed_import_resolves_to_the_imported_entity(tmp_path):
    """`only: czero=>zzero` 必须内联 **zzero**（dp/`f2c_c16`），不是裸名。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, r = _convert(tmp_path, {
        "mc.f90": _MOD,
        "u.f90": "subroutine u( g, c )\n"
                 "  use MC, only: czero=>zzero\n"
                 "  implicit none\n"
                 "  complex(8) :: g, c\n"
                 "  if( g == czero ) c = czero\n"
                 "end subroutine\n"})
    rc, cpp = _compile(out, "u")
    text = cpp.read_text()
    body = [ln for ln in text.splitlines() if "g ==" in ln]
    assert body, "the fixture must still exercise the comparison:\n" + text[:800]
    line = body[0]
    assert "f2c_c16{0.0, 0.0}" in line, (
        "别名 `czero` 应解析到被导入的 `zzero`（complex(dp) = f2c_c16），"
        "而不是发一个未声明的裸名，也不是模块里同名的 sp 版本：\n" + line)
    assert "zzero" not in line, (
        "模块原名不该出现在使用点（PARAMETER 无存储，内联才对）：\n" + line)
    assert rc.returncode == 0, rc.stderr[:2000]


def test_a_non_renamed_import_still_obeys_the_shadow_rule(tmp_path):
    """(留在 unit —— 两条都查 u.cpp 这一个 TU 的**生成码文本**。并列的「多别名
    ONLY 列表整单元编得过」已迁 e2e_multi/use_rename_alias_is_not_shadowed:
    那里 u.f90 由驱动调用, 泄漏的裸名直接变成构建失败, 比文本断言更强。)

    **2026-10-10 重审（实测）**: 「两条都查 u.cpp 这一个 TU」不需要 unit ——
    「使用点」本身就是合并文本里唯一的位置: 模块自己的 `mc.cpp` 里有
    `static f2c_c16 zzero = f2c_c16{0.0, 0.0};`, 所以**裸值**没有判别力, 但
    `g == f2c_c16{0.0, 0.0}`(带比较前缀)只出现在 u.cpp, 实测计数 1;
    `g == zzero` 计数 0。两条判据已分别迁
    `tests/codegen_check_multi/renamed_value_alias_resolves_to_the_imported_entity`
    与 `.../non_renamed_import_still_obeys_the_shadow_rule`（第二条的 `rc` 本来
    就未被断言, 是纯文本判据）。留在这里的只有 test 1 结尾的
    `g++ -fsyntax-only` —— codegen_check 不编译。
    """
    """反向红线：无 rename 的导入仍受遮蔽规则约束（本地同名声明胜出）。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    out, r = _convert(tmp_path, {
        "mc.f90": _MOD,
        "u.f90": "subroutine u( c )\n"
                 "  use MC, only: zzero\n"
                 "  implicit none\n"
                 "  complex(8) :: c\n"
                 # A LOCAL declaration of the same name shadows the import
                 # (F2018 11.3.2) — it must win.
                 "  complex(8), parameter :: zzero = (9.0d0, 9.0d0)\n"
                 "  c = zzero\n"
                 "end subroutine\n"})
    rc, cpp = _compile(out, "u")
    text = cpp.read_text()
    assert "9.0" in text, (
        "本地声明的 `zzero` 必须遮蔽同名的 USE 导入：\n" + text[:800])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
