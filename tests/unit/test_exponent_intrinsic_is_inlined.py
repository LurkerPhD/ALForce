"""`EXPONENT` 与 `IEEE_SUPPORT_*` 是内建，必须内联到运行期。

（`EXPONENT` 见下；`IEEE_SUPPORT_*` 的语料事实：`ieeeck.f` 经
`USE, INTRINSIC :: IEEE_ARITHMETIC` 引入，gfortran 给模块过程 mangled 名，
而 deepf2c 发射裸 `ieee_support_inf_` —— 该符号不存在。）

语料事实（eddM2 baseline 链接失败，`SRC/strsyl3.cpp:243`，源码 `strsyl3.f:488`）：

```fortran
      INTRINSIC          ABS, EXPONENT, MAX, MIN, REAL
...
      BUF = BUF*2.E0**EXPONENT( SCALOC )
```

发射成

```cpp
buf = buf * f2c::pow(2.E0f, F2C_ABI_PROC(exponent)(f2c_arg(scaloc)));
```

```
ld: undefined reference to `exponent_'
```

**根因是内建表不完整**：`EXPONENT` 只在 `INTEGER_RETURNING_INTRINSICS`（那是
"返回什么类型"的表），**不在 `FORTRAN_INTRINSIC_TO_C` / `INTRINSIC_NAMES`**
（那才是"这是不是一个内建"的判据）。于是 `is_intrinsic=False`，走用户过程调用。

`INTRINSIC` 属性声明**不是**原因 —— 受控实测：**去掉声明同样错**。

**修法**：给出运行期实现并登记。Fortran 规定 `EXPONENT(X)` 返回 e 使
`X = f * 2**e` 且 `0.5 <= |f| < 1`（F2018 16.9.75）—— 正是 C 的 `frexp` 指数。
已逐例对照 gfortran 验证（含负号与量级）：

```
EXPONENT(1.0)=1  (0.5)=0  (2.0)=2  (0.75)=0  (8.0)=4  (0.125)=-2  (-3.0)=2  (0.0)=0
```

结果 kind 是 DEFAULT integer（与 NINT/LEN 同理：结果 kind 不出现在实参里），
所以用 `{w}` 占位由调用方命名宽度。

本文件断言：
1. **语义**：运行期 `f2c::exponent` 与 gfortran 逐例一致；
2. **发射**：真实语料里 `EXPONENT(x)` 是内建调用，不是 `exponent_`；
3. **编译**：真实语料转换后可编译（这正是原链接错误）。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LAPACK = ROOT / "benchmarks" / "lapack"

# (argument, gfortran EXPONENT) — measured by compiling and running the
# values through gfortran, not from the standard's prose.
EXPECTED = [
    ("1.0f", 1), ("0.5f", 0), ("2.0f", 2), ("0.75f", 0),
    ("0.0f", 0), ("8.0f", 4), ("0.125f", -2), ("-3.0f", 2), ("1.5f", 1),
]


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 900)
    return subprocess.run(cmd, **kw)


def test_the_runtime_exponent_matches_gfortran(tmp_path):
    """语义红线：`frexp` 的指数就是 Fortran 的 EXPONENT。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    calls = "\n".join(
        f'    printf("%s -> %d\\n", "{a}", (int)f2c::exponent<f2c_i4>({a}));'
        for a, _ in EXPECTED)
    src = tmp_path / "t.cpp"
    src.write_text(
        '#include "runtime/common.h"\n#include <cstdio>\n'
        "int main() {\n" + calls + "\n    return 0;\n}\n")
    exe = tmp_path / "t"
    rc = _run(["g++", "-std=c++17", "-O0", "-I", str(ROOT / "src"),
               "-o", str(exe), str(src)])
    assert rc.returncode == 0, rc.stderr[:2000]
    out = _run([str(exe)])
    assert out.returncode == 0, out.stderr[:800]
    got = [int(ln.rsplit("->", 1)[1]) for ln in out.stdout.strip().splitlines()]
    want = [v for _, v in EXPECTED]
    assert got == want, (
        f"EXPONENT 语义不符 gfortran：\n  got  {got}\n  want {want}\n"
        + out.stdout)


@pytest.mark.skipif(not (LAPACK / "SRC" / "strsyl3.f").exists(),
                    reason="needs the reference-LAPACK sources")
@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_the_real_corpus_inlines_exponent(tmp_path):
    """真实语料：`strsyl3.f` 的 `EXPONENT(SCALOC)`。"""
    src = tmp_path / "src" / "SRC"
    src.mkdir(parents=True)
    shutil.copy(LAPACK / "SRC" / "strsyl3.f", src / "strsyl3.f")
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(tmp_path / "src"), "-o", str(out)])
    cpp = list(out.glob("**/strsyl3.cpp"))
    assert cpp, ("no strsyl3.cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-400:])
    text = cpp[0].read_text()
    assert "F2C_ABI_PROC(exponent)" not in text, (
        "`EXPONENT` 是标准内建，不能被当作外部过程发射 —— 那会链接失败在 "
        "`exponent_`（`INTRINSIC` 属性声明不是原因，去掉声明同样错）：\n"
        + "\n".join(ln for ln in text.splitlines() if "exponent" in ln)[:600])
    assert "f2c::exponent" in text, (
        "夹具必须仍包含 EXPONENT 的内建调用：\n" + text[:800])
    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
               "-I", str(ROOT / "src"), str(cpp[0])])
    assert rc.returncode == 0, rc.stderr[:2000]


def test_a_user_procedure_named_exponent_is_not_hijacked(tmp_path):
    """反向红线：用户自己的 `exponent` 过程不能被当成内建。"""
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    src = tmp_path / "src" / "SRC"
    src.mkdir(parents=True)
    (src / "u.f90").write_text(
        "subroutine u( a, r )\n"
        "  implicit none\n"
        "  real :: a, r\n"
        "  r = a\n"
        "end subroutine\n")
    (src / "m.f90").write_text(
        "subroutine m( x, y )\n"
        "  implicit none\n"
        "  real :: x, y\n"
        "  external :: exponent\n"          # a USER procedure of that name
        "  call exponent( x, y )\n"
        "end subroutine\n")
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(tmp_path / "src"), "-o", str(out)])
    cpp = list(out.glob("**/m.cpp"))
    assert cpp, ("no m.cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-400:])
    text = cpp[0].read_text()
    assert "f2c::exponent" not in text, (
        "`EXTERNAL :: exponent` 说明那是**用户过程**，不能内联成内建：\n"
        + text[:800])


@pytest.mark.skipif(not (LAPACK / "SRC" / "ieeeck.f").exists(),
                    reason="needs the reference-LAPACK sources")
@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_the_real_corpus_inlines_ieee_support(tmp_path):
    """真实语料：`ieeeck.f` 的 `USE, INTRINSIC :: IEEE_ARITHMETIC` 查询。

    gfortran 给模块过程 **mangled** 名
    （`__ieee_arithmetic_MOD_ieee_support_inf_4`），deepf2c 发射的裸
    `ieee_support_inf_` **不存在于任何地方**。
    """
    src = tmp_path / "src" / "SRC"
    src.mkdir(parents=True)
    shutil.copy(LAPACK / "SRC" / "ieeeck.f", src / "ieeeck.f")
    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(tmp_path / "src"), "-o", str(out)])
    cpp = list(out.glob("**/ieeeck.cpp"))
    assert cpp, ("no ieeeck.cpp emitted:\n"
                 + (r.stdout or "")[-1200:] + (r.stderr or "")[-400:])
    text = cpp[0].read_text()
    assert "F2C_ABI_PROC(ieee_support" not in text, (
        "`IEEE_SUPPORT_*` 是 IEEE_ARITHMETIC 的模块过程，不能发射成同名外部"
        "符号（那要链接到 `__ieee_arithmetic_MOD_...`）：\n"
        + "\n".join(ln for ln in text.splitlines() if "ieee_support" in ln)[:600])
    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
               "-I", str(ROOT / "src"), str(cpp[0])])
    assert rc.returncode == 0, rc.stderr[:2000]


def test_ieee_support_is_true_like_gfortran(tmp_path):
    """语义红线：`IEEE_SUPPORT_INF/NAN` 恒为 `.TRUE.`。

    断言比对的是运行库的**规范 `.TRUE.` 值**（`F2C_TRUE4`），不是字面量
    `-1`：`.TRUE.` 的位模式按目标编译器不同（gfortran = 1 / ifort = -1，
    两者都实测过），把它钉成某一个目标的数字会让测试只在那个目标下成立。
    """
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    src = tmp_path / "t.cpp"
    src.write_text(
        '#include "runtime/common.h"\n#include <cstdio>\n'
        "int main() {\n"
        "    float f = 0; double d = 0; f2c_c8 c{}; f2c_c16 z{};\n"
        "    printf(\"TRUE=%d\\n\", (int)F2C_TRUE4.val);\n"
        "    printf(\"%d %d %d %d\\n\",\n"
        "        (int)f2c::ieee_support_inf(f), (int)f2c::ieee_support_inf(d),\n"
        "        (int)f2c::ieee_support_inf(c), (int)f2c::ieee_support_inf(z));\n"
        "    printf(\"%d %d %d %d\\n\",\n"
        "        (int)f2c::ieee_support_nan(f), (int)f2c::ieee_support_nan(d),\n"
        "        (int)f2c::ieee_support_nan(c), (int)f2c::ieee_support_nan(z));\n"
        "    return 0;\n}\n")
    exe = tmp_path / "t"
    rc = _run(["g++", "-std=c++17", "-O0", "-I", str(ROOT / "src"),
               "-o", str(exe), str(src)])
    assert rc.returncode == 0, rc.stderr[:2000]
    out = _run([str(exe)])
    lines = out.stdout.strip().splitlines()
    assert lines, "探针没有输出（多半是段错误）"
    true_val = [ln.split("=", 1)[1] for ln in lines if ln.startswith("TRUE=")]
    assert true_val, "探针没报出规范 .TRUE. 值：\n" + out.stdout
    want = " ".join([true_val[0]] * 4)
    assert lines[1:] == [want, want], (
        "两个查询都必须为 `.TRUE.`（即运行库的规范值 "
        f"{true_val[0]}）—— 实测：\n" + out.stdout)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
