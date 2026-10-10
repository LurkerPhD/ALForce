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
    """`LA_ISNAN` 必须解析到具体过程；裸泛型名就是编译错误本身。"""
    out, r = _convert(tmp_path)
    cpp = list(out.glob("**/slassq.cpp"))
    assert cpp, ("no slassq.cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    text = cpp[0].read_text()

    import re
    bare = [ln.strip() for ln in text.splitlines()
            if re.search(r"(?<![\w.])la_isnan\s*\(", ln)]
    assert not bare, (
        "泛型接口名 `LA_ISNAN` 漏进了生成代码。它必须被解析成具体过程"
        "（`SISNAN`/`DISNAN`），否则 C++ 里根本没有这个名字：\n  "
        + "\n  ".join(bare))

    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
               "-I", str(ROOT / "src"), str(cpp[0])])
    assert rc.returncode == 0, (
        "生成的 C++ 未通过编译 —— 这正是语料的 `'la_isnan' was not declared` "
        "与 `'__la_xisnan_MOD_sisnan' was not declared`：\n"
        + rc.stderr[:2500])


def test_the_module_mangled_call_gets_the_module_header(tmp_path):
    """留在 unit —— 同上: 判据是「**slassq.cpp 这一个 TU** include 了模块头」,
    而 `--multi` 会把 `la_xisnan.cpp`(自己就 include `la_xisnan.h`)一起拼进来,
    于是 `any("la_xisnan.h" in ln)` 恒真 —— 空转的门禁比没有更糟。

    **2026-10-10 重审（实测）**: 断言只要**换一个谓词**就不再空转 ——
    「恰好几个 TU include 了它」是计数: `la_xisnan.h` 在两个 TU 里
    (定义它的 la_xisnan.cpp + 调用它的 slassq.cpp), 换成模块头就变 1。
    本文件两条判据已迁
    `tests/codegen_check_multi/generic_interface_resolves_to_its_specific_proc`
    （实测: `la_isnan(` 计数 0、调用点 mangled 名计数 1、include 计数 2;
    换成裸泛型名 + sisnan.h 后三条全红）。
    留在这里的是 `g++ -fsyntax-only`(codegen_check 不编译)。
    """
    """调用用模块 mangled 名，就必须 include 那个模块的头。

    `SISNAN` 有两个同名定义：`SRC/sisnan.f` 的**顶层**函数，和
    `LA_XISNAN` 的**模块过程**。它们连接名不同——`sisnan_` vs
    `__la_xisnan_MOD_sisnan`。`slassq` 通过 `use LA_XISNAN` 拿到的是后者，
    所以头必须是 `la_xisnan.h`。
    """
    out, r = _convert(tmp_path)
    cpp = list(out.glob("**/slassq.cpp"))
    assert cpp, ("no slassq.cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-500:])
    text = cpp[0].read_text()
    incs = [ln.strip() for ln in text.splitlines() if ln.startswith("#include")]
    uses_module_symbol = "F2C_ABI_MODULE(la_xisnan, sisnan)" in text \
        or "F2C_ABI_MODULE(la_xisnan, disnan)" in text
    # Asserted, not guarded on.  An `if uses_module_symbol:` around the only
    # assertion makes the whole case a silent no-op the moment the emission
    # changes shape — the exact failure mode it exists to catch.  Verified
    # discriminating: at 9b292dbc^ this fires, reporting the module-mangled
    # name it is meant to reject.
    assert uses_module_symbol, (
        "调用没有发射模块 mangled 名 —— `use LA_XISNAN` 拿到的应该是 "
        "`__la_xisnan_MOD_sisnan`，而不是顶层 `sisnan_`")
    assert any("la_xisnan.h" in ln for ln in incs), (
        "调用发射的是模块 mangled 名 `__la_xisnan_MOD_sisnan`，"
        "声明它的头是 la_xisnan.h；include `sisnan.h` 声明的是**另一个"
        "符号** `sisnan_`（SRC/sisnan.f 的顶层函数）：\n  "
        + "\n  ".join(incs))


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
