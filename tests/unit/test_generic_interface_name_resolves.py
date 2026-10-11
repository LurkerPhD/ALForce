"""`use LA_XISNAN` 的调用方：泛型名必须解析，且必须 include 对头。

语料事实（eddI baseline，`SRC/slassq.cpp`）：

```
SRC/slassq.cpp:30:9: error: 'la_isnan' was not declared in this scope
   30 |     if (la_isnan(scale) || la_isnan(sumsq)) {
src/runtime/abi_mangle.h:20:38: error: '__la_xisnan_MOD_sisnan' was not declared
   88 |   if (amed > 0.0 || F2C_ABI_MODULE(la_xisnan, sisnan)(f2c_arg(amed))) {
```

同一个逻辑调用在**同一个文件里**被发射成两种形式：

```
if (la_isnan(scale) || la_isnan(sumsq))                    ← 泛型名，未解析
if (amed > 0.0 || F2C_ABI_MODULE(la_xisnan,sisnan)(...))   ← 已解析到具体过程
```

实测 HIR（`GenericInterfaceResolvePass._resolve_call` 的钩子）确认这与实参类型
无关：4 个调用的实参 `cpp_type` **全部是 `f2c_r4`**，形状完全相同，但只有
`amed` 那两个被解析。

`LA_XISNAN` 定义（`SRC/la_xisnan.F90`）：

```fortran
module LA_XISNAN
   interface LA_ISNAN
   module procedure SISNAN          ← 与 SRC/sisnan.f 的**顶层** SISNAN 同名
   module procedure DISNAN
   end interface
contains
   logical function SISNAN( x ) ... end function
```

**两件事各自都是缺陷**：
1. `SRC/sisnan.f` 的顶层 `LOGICAL FUNCTION SISNAN` 与模块过程同名。调用发射的是
   **模块 mangled 名** `__la_xisnan_MOD_sisnan`，所以必须 include
   `la_xisnan.h`，而 include 决策按"顶层优先"选了 `sisnan.h` —— 两者是
   **不同符号**。（R26 的镜像：那里顶层是对的，这里模块是对的，判据不能只看
   有没有 `EXTERNAL`。）
2. 泛型名 `la_isnan` 在两个调用点没被解析，**直接漏进生成代码**。

本文件断言：同形的最小夹具（原来读的是 git-ignored 的 ``benchmarks/lapack``）
转换后 `slassq.cpp` 既不出现裸泛型名，也不 include 同名的顶层定义那个头，
并且能通过编译。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# slassq 的依赖，最小化：LA_XISNAN 家族 + 同名的顶层 SISNAN。
#
#   SRC/la_xisnan.F90  —— LA_XISNAN 模块：泛型接口 LA_ISNAN + 两个具体过程。
#   SRC/sisnan.f       —— 与模块过程**同名**的顶层外部函数（连接名 `sisnan_`
#                         vs `__la_xisnan_MOD_sisnan`）——它才是"include 错头"
#                         的那一半。
#   SRC/slassq.f90     —— 调用方：`use LA_XISNAN, only: LA_ISNAN`，用泛型名调用
#                         自己的 REAL 哑元 `scale`/`sumsq`；文件里还有一个
#                         **同名不同类型的兄弟单元** `keepscale`。
#
# `keepscale` 是缺陷 2 的触发条件：`_get_arg_types` 读的是一张**按名字合并**的
# 扁平表（`gs.items()`，后写覆盖先写），于是 `slassq` 自己的 REAL `scale` 被
# `keepscale` 的 INTEGER `scale` 顶掉，泛型调用就再也匹配不上单精度的 `SISNAN`
# —— 裸 `la_isnan` 漏进生成代码。权威是**本单元自己的声明**（`lookup_in_unit`）。
_FIXTURE = {
    "SRC/la_xisnan.F90": (
        "module LA_XISNAN\n"
        "   interface LA_ISNAN\n"
        "   module procedure SISNAN\n"
        "   module procedure DISNAN\n"
        "   end interface\n"
        "contains\n"
        "   logical function SISNAN( x )\n"
        "   real :: x\n"
        "   SISNAN = x.ne.x\n"
        "   end function SISNAN\n"
        "   logical function DISNAN( x )\n"
        "   double precision :: x\n"
        "   DISNAN = x.ne.x\n"
        "   end function DISNAN\n"
        "end module LA_XISNAN\n"),
    "SRC/sisnan.f": (
        "      LOGICAL FUNCTION SISNAN( X )\n"
        "      REAL               X\n"
        "      SISNAN = X.NE.X\n"
        "      END\n"),
    "SRC/slassq.f90": (
        "subroutine slassq( n, x, incx, scale, sumsq )\n"
        "   use LA_XISNAN, only: LA_ISNAN\n"
        "   implicit none\n"
        "   integer :: n, incx\n"
        "   real :: x(*), scale, sumsq\n"
        "   if( la_isnan( scale ) .or. la_isnan( sumsq ) ) then\n"
        "      scale = 0.0\n"
        "      sumsq = 1.0\n"
        "   end if\n"
        "end subroutine slassq\n"
        "\n"
        "subroutine keepscale( scale )\n"
        "   implicit none\n"
        "   integer :: scale\n"
        "   scale = scale + 1\n"
        "end subroutine keepscale\n"),
}


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 900)
    return subprocess.run(cmd, **kw)


def _convert(tmp_path: Path):
    src = tmp_path / "src"
    for rel, text in _FIXTURE.items():
        dst = src / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text)
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    return out, r


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_a_generic_interface_name_never_reaches_the_emitted_code(tmp_path):
    """编译判据：泛型名漏进生成码就是编译错误本身。

    生成文本那一半已迁
    ``tests/codegen_check_multi/generic_interface_resolves_to_its_specific_proc``
    （``CHECK: NOT la_isnan(`` 钉裸泛型名不得出现；
    ``CHECK: HAS F2C_ABI_MODULE(la_xisnan, sisnan)(f2c_arg(scale))`` 钉调用点
    解析到具体过程；``CHECK: COUNT 2 #include "la_xisnan.h"`` 钉 include 的
    是两个 TU 之间的模块头）。留在这里的是 codegen_check 表达不了的那一半：
    ``g++ -fsyntax-only``（codegen_check 只转译、不编译）。
    """
    out, r = _convert(tmp_path)
    cpp = list(out.glob("**/slassq.cpp"))
    assert cpp, ("no slassq.cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])

    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
               "-I", str(ROOT / "src"), str(cpp[0])])
    assert rc.returncode == 0, (
        "生成的 C++ 未通过编译 —— 这正是语料的 `'la_isnan' was not declared` "
        "与 `'__la_xisnan_MOD_sisnan' was not declared`：\n"
        + rc.stderr[:2500])


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
