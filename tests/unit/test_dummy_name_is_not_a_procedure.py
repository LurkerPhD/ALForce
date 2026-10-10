"""哑元名的定义者，是本单元自己的声明，不是别处的同名过程。

语料事实（``SRC/stgsyl.f``，实编译失败）：

    BLAS/TESTING/dblat2.h:24:23: error: default argument given for
      parameter 3 of 'void xerbla_(void*, void*, f2c_i4)'
    BLAS/SRC/xerbla.h:9:23: note: previous specification here

``stgsyl.cpp`` 同时 include 了 ``BLAS/SRC/xerbla.h`` 和
``BLAS/TESTING/dblat2.h`` —— 两个头各自声明一次 ``xerbla_``，都带同一个尾部
默认实参，而 C++ 只允许默认实参出现一次。

第二个 include 是 ``LDE`` 引来的：``stgsyl.f`` 把它声明成 **INTEGER 哑元**
（``INTEGER IJOB, INFO, LDA, LDB, LDC, LDD, LDE, LDF,``），而
``BLAS/TESTING/dblat2.f:3155`` 定义了 ``LOGICAL FUNCTION LDE``。include 决策
把 ``LDE`` 当成了跨文件过程调用，于是拉进 ``dblat2.h``。

``_check_call_target`` 里本来就有"哑元不是跨文件调用"的判据，但它把这个判据
**外包给了被扁平化的全局符号表**：

    if cname_lower in sc.unit_param_names:
        _csym = self._gs.lookup(cname_lower)          # ← 全局表里是 dblat2 的
        if not (_csym.is_external or _csym.used_as_function):
            return                                    # ← 于是没 return

全局符号表按**名字**存，``lde`` 只有一个位置，谁最后写谁赢 —— 结果
``is_external=True, is_procedure=True``，正是 ``dblat2.f`` 那个函数。于是
"本单元自己的声明"这个判据被"别处存在同名过程"顶掉了。

**本单元自己的声明**在符号表里是有权威来源的：作用域按单元划分
（``enter_scope(unit_name)``），``lookup_in_unit(unit, name)`` 只查该单元自己
的作用域、不做全局回退 —— 它的注释就写着这是给"读宿主局部量"的消费方用的。
判据必须来自这里，而不是一张按名字合并的表。

本文件断言两件不同的事：
1. **同一形状的夹具**：``caller`` 的 INTEGER 哑元 ``LDE`` 撞上别处的同名
   ``LOGICAL FUNCTION LDE``；``caller.cpp`` 不得 include 那个定义者的头，
   并且 ``g++ -fsyntax-only`` 通过；真正的依赖 ``SRC/xerbla.h`` 仍必须在。
2. **表示本身**：单元作用域必须把同名哑元与别处的同名过程分开。
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

# 与语料同形的最小夹具（原来的 NEEDED 列表读的是 benchmarks/lapack，
# 那是 git-ignored 的语料目录，测试因此可以整片地被跳过）：
#
#   SRC/caller.f       —— stgsyl 的位置：INTEGER 哑元 ``LDE``，并且把 ``LDE``
#                         当作实参传给跨文件调用（语料里是
#                         ``CALL STGSY2(..., LDE, ...)``）—— 正是这一步让
#                         include 决策去问"``LDE`` 是过程吗"。
#   SRC/helper.f       —— 那个被调用的外部过程。
#   SRC/xerbla.f       —— caller 真正调用的外部过程（错误处理），它的头
#                         必须仍然被 include。
#   TESTING/lde_def.f  —— dblat2 的位置：``EXTERNAL LDE``（使 ``lde`` 在全局表
#                         里成为"外部过程"）+ 同名 ``LOGICAL FUNCTION LDE``
#                         + 它自己那份 ``XERBLA``（正是这份声明与
#                         ``SRC/xerbla.h`` 撞同一个默认实参）。
_FIXTURE = {
    "SRC/caller.f": (
        "      SUBROUTINE CALLER( N, A, LDE )\n"
        "      INTEGER            N, LDE\n"
        "      REAL               A( LDE, * )\n"
        "      IF( LDE.LT.MAX( 1, N ) ) THEN\n"
        "         CALL XERBLA( 'CALLER', -3 )\n"
        "      END IF\n"
        "      CALL HELPER( N, LDE )\n"
        "      END\n"),
    "SRC/helper.f": (
        "      SUBROUTINE HELPER( N, LD )\n"
        "      INTEGER            N, LD\n"
        "      END\n"),
    "SRC/xerbla.f": (
        "      SUBROUTINE XERBLA( SRNAME, INFO )\n"
        "      CHARACTER*(*)      SRNAME\n"
        "      INTEGER            INFO\n"
        "      END\n"),
    "TESTING/lde_def.f": (
        "      SUBROUTINE LDEUSE( X, Y, N, F )\n"
        "      LOGICAL            LDE, F\n"
        "      EXTERNAL           LDE\n"
        "      INTEGER            N\n"
        "      REAL               X( N ), Y( N )\n"
        "      F = LDE( X, Y, N )\n"
        "      END\n"
        "      LOGICAL FUNCTION LDE( X, Y, N )\n"
        "      INTEGER            N\n"
        "      REAL               X( N ), Y( N )\n"
        "      LDE = X( 1 ).EQ.Y( 1 )\n"
        "      END\n"
        "      SUBROUTINE XERBLA( SRNAME, INFO )\n"
        "      CHARACTER*(*)      SRNAME\n"
        "      INTEGER            INFO\n"
        "      END\n"),
}


def _run(cmd, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("timeout", 900)
    return subprocess.run(cmd, **kw)


@pytest.mark.skipif(shutil.which("g++") is None, reason="needs g++")
def test_a_dummy_name_is_not_a_cross_file_procedure(tmp_path):
    """``LDE`` 是 caller 自己的 INTEGER 哑元，不得引来同名过程那个头。

    留在 unit —— 判据是「**caller.cpp 这一个 TU** include 了哪些头」。
    codegen_check 单文件模式只看单个 stem 的 .cpp, multifile 的 `--multi` 把
    gen/ 下全部 .cpp/.h 拼起来, 而 `lde_def.cpp` 自己就 include `lde_def.h`
    ⇒ `NOT ... lde_def.h` 会命中它自己。只有 unit 能指定读某个 TU。
    (另一条 `test_lookup_in_unit_separates_same_named_symbols` 查 Python 符号表,
     同属 unit。)

    **2026-10-10 重审（实测, 结论未变但理由换了）**: `NOT lde_def.h` 确实会命中
    它自己, 但 `COUNT 1 lde_def.h` 是**判别性**的（正确树计数 1; caller 被引来后
    计数 2）—— 判据本身可表达。真正挡住迁移的是**夹具的目录形状**:
    caller/helper/xerbla 与 lde_def 必须分处 SRC/ 与 TESTING/ 两棵子树, include
    决策才给出正确结果（实测: 把四个源摊到同一层, caller.cpp 改 include
    `TESTING/lde_def.h` 且丢掉 xerbla.h —— 因为 `xerbla` 也有两个顶层定义者）。
    而 codegen_check_multi 承载不了子目录: runner.py 判定「converted」用的是
    `gen/<test>/*.cpp` 这个**非递归** glob, 子目录里的产物看不见 ⇒ CONVERT_FAIL。

    red（修前）：include 列表里多出 ``TESTING/lde_def.h``；那个头与
    ``SRC/xerbla.h`` 各带一份默认实参，g++ 直接报
    ``default argument given for parameter 3``。
    """
    src = tmp_path / "src"
    for rel, text in _FIXTURE.items():
        dst = src / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text)

    out = tmp_path / "out"
    r = _run([sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
              str(src), "-o", str(out)])
    cpp = list(out.glob("**/caller.cpp"))
    assert cpp, ("no caller.cpp emitted:\n"
                 + (r.stdout or "")[-1500:] + (r.stderr or "")[-500:])
    incs = [ln.strip() for ln in cpp[0].read_text().splitlines()
            if ln.startswith("#include")]
    # 正例：真正的依赖必须还在（防"对所有哑元一律 return"过度修复）。
    assert any("xerbla.h" in ln and "TESTING" not in ln for ln in incs), (
        "xerbla 是 caller 真正调用的外部过程，声明它的头必须还在。"
        "实际 include:\n  " + "\n  ".join(incs))
    assert not any("lde_def.h" in ln for ln in incs), (
        "`LDE` 是 caller 自己的 INTEGER 哑元，不是跨文件调用；"
        "lde_def.h 只因为 TESTING/lde_def.f 里有个同名 `LOGICAL FUNCTION LDE` "
        "才被拉进来，"
        "而它顺带声明的 xerbla_ 与 SRC/xerbla.h 的重复默认实参直接让编译失败：\n"
        "  TESTING/lde_def.h:11:23: error: default argument given for "
        "parameter 3 of 'void xerbla_(void*, void*, f2c_i4)'\n"
        "实际 include:\n  " + "\n  ".join(incs))

    rc = _run(["g++", "-std=c++17", "-fsyntax-only", "-I", str(out),
               "-I", str(ROOT / "src"), str(cpp[0])])
    assert rc.returncode == 0, (
        "生成的 C++ 未通过编译 —— 两个同名声明各带一份默认实参：\n"
        + rc.stderr[:2500])


def test_lookup_in_unit_separates_same_named_symbols():
    """表示本身：单元作用域必须把同名哑元与别处的同名过程分开。

    ``lookup_in_unit`` 的存在意义就是这个（它不做全局回退）；只要它还成立，
    "哑元是不是外部过程"就有权威判据可问，不必再问按名字合并的全局表。
    """
    from src.symbol_table import ScopedSymbolTable
    from src.hir.nodes import HirSymbol

    st = ScopedSymbolTable()
    # 全局作用域（scope 0）：别处的同名过程（lde_def.f 的
    # LOGICAL FUNCTION LDE）。扫描 caller 时它就在这里。
    st._scopes[0]["lde"] = HirSymbol(name="lde", cpp_name="lde",
                                     is_external=True, is_procedure=True)
    # caller 自己的作用域：一个 INTEGER 哑元。
    st.enter_scope("caller")
    st._scopes[-1]["lde"] = HirSymbol(name="lde", cpp_name="lde")

    own = st.lookup_in_unit("caller", "lde")
    assert own is not None and not own.is_external, (
        "caller 自己的 `lde` 是 INTEGER 哑元，不是外部过程；"
        f"实际: {own!r}")
    # 从**别的**单元看（它的作用域里没有 lde），扁平回退命中的是 lde_def 那个
    # —— 也就是 `_check_call_target` 走全局表时会得到的答案。
    st.enter_scope("someother")
    assert st.lookup("lde").is_external, (
        "不属于本单元时，回退到全局表得到的仍是别处的同名过程 —— 这正是"
        "`_check_call_target` 不该拿全局表做这个判断的原因；而"
        "`lookup_in_unit` 对每个单元都给得出它自己的答案")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
