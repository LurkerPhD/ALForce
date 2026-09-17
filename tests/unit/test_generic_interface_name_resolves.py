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

本文件断言：真实语料转换后 `slassq.cpp` 既不出现裸泛型名，能通过编译。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAPACK = ROOT / "benchmarks" / "lapack"

# slassq 的依赖：LA_CONSTANTS（PARAMETER 内联）+ LA_XISNAN 家族
NEEDED = (
    "SRC/slassq.f90",
    "SRC/la_constants.f90",
    "SRC/la_xisnan.F90",
    "SRC/sisnan.f",
    "SRC/disnan.f",
    "SRC/slaisnan.f",
    "SRC/dlaisnan.f",
)


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 900)
    return subprocess.run(cmd, **kw)


@pytest.mark.skipif(
    not all((LAPACK / r).exists() for r in NEEDED),
    reason="needs the reference-LAPACK sources")
@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_a_generic_interface_name_never_reaches_the_emitted_code(tmp_path):
    """`LA_ISNAN` 必须解析到具体过程；裸泛型名就是编译错误本身。"""
    src = tmp_path / "src"
    for rel in NEEDED:
        dst = src / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(LAPACK / rel, dst)

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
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


@pytest.mark.skipif(
    not all((LAPACK / r).exists() for r in NEEDED),
    reason="needs the reference-LAPACK sources")
def test_the_module_mangled_call_gets_the_module_header(tmp_path):
    """调用用模块 mangled 名，就必须 include 那个模块的头。

    `SISNAN` 有两个同名定义：`SRC/sisnan.f` 的**顶层**函数，和
    `LA_XISNAN` 的**模块过程**。它们连接名不同——`sisnan_` vs
    `__la_xisnan_MOD_sisnan`。`slassq` 通过 `use LA_XISNAN` 拿到的是后者，
    所以头必须是 `la_xisnan.h`。
    """
    src = tmp_path / "src"
    for rel in NEEDED:
        dst = src / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(LAPACK / rel, dst)

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    cpp = list(out.glob("**/slassq.cpp"))
    assert cpp, ("no slassq.cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-500:])
    text = cpp[0].read_text()
    incs = [ln.strip() for ln in text.splitlines() if ln.startswith("#include")]
    uses_module_symbol = "F2C_ABI_MODULE(la_xisnan, sisnan)" in text \
        or "F2C_ABI_MODULE(la_xisnan, disnan)" in text
    if uses_module_symbol:
        assert any("la_xisnan.h" in ln for ln in incs), (
            "调用发射的是模块 mangled 名 `__la_xisnan_MOD_sisnan`，"
            "声明它的头是 la_xisnan.h；include `sisnan.h` 声明的是**另一个"
            "符号** `sisnan_`（SRC/sisnan.f 的顶层函数）：\n  "
            + "\n  ".join(incs))


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
