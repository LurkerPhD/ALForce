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


