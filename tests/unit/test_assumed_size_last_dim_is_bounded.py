"""被忽略的末维必须是有界占位，且没有任何产出者能命名"无末维"的 arr。

前提（用户给定）：**alforce 接收到的 Fortran 源码不存在不符合合法性的写法**。

在这个前提下，末维 extent 的每一个读者都对应一个 gfortran 明确拒绝的写法
（实测，gfortran -std=f2018）：

    a = 0.0        -> Error: The upper bound in the last dimension must
                      appear in the reference to the assumed size array
    b = a          -> 同上（b、a 两侧都报）
    a(:, :) = 0.0  -> Error: Rightmost upper bound of assumed size array
                      section not specified
    a(1:lda, :)    -> 同上
    ──────────────────────────────────────────
    a(1:lda, 1:n)  -> OK        ← 唯一合法的整段写法
    a(1, 2)        -> OK

所以：末维的 **extent** 是死的；末维的 **lower bound** 是活的（`operator()`
和 `.col()` 都读 `_lb[N-1]`）—— 这就是 `_lb.fill(1)` 有意义而
`_dims[N-1]` 只是占位的原因。

但"死"只在**有界**的前提下成立：`capacity() = ∏ dims` 是唯一被末维影响的
索引量，它出现在视图的整数组赋值里：

    void operator=(U val) {
        if (_is_view()) { for (int i = 0; i < capacity(); i++) _view_ptr[i] = val; }
    }

填充值为 1 时 `capacity()` 退化成 ∏(已知维) —— 恰好是**第一个 slab** 的大小，
而调用方声明 `A(LDA,N)` 时存储 `LDA*N ≥ LDA`，所以即使写了非法源码也不会越界。
填充值任意时就不是这样了。

本文件断言两件事：
1. **表示**：假定大小哑元发射出的视图，末维是**有界**占位，秩等于 Fortran 秩。
2. **唯一性**：没有任何产出者能命名"没有末维"的 arr（`f2c::arr<T, 0>`）——
   那是唯一能让无界末维溜进生成物的口子，删掉它，"末维有界"就不再有例外路径。

**填充值为什么必须是 1**（而不是"随便一个有界值"）由运行期探针
`tests/runtime/assumed_size_last_dim_is_bounded.cpp` 断言：它真的跑一次整数组
赋值并检查后置哨兵。原测试用 `-fsanitize=address` 但**只加 `-c`（只编译不
运行）**，而 ASan 的越界检测是纯运行时的 —— 那条断言实际只测到"能编译"。
"""

from __future__ import annotations

import pytest


# ── 1. 表示：末维是有界占位，秩等于 Fortran 秩 ──────────────────────

def test_assumed_size_view_keeps_rank_and_bounds_the_last_dim():
    """`A(LDA,*)` 发射成 `arr<T,2>(p, {lda, <有界占位>})`：秩=2，末维有界。

    (留在 unit —— 它直接调 `_emit_array_derefs` 这个 Python 函数, 属 API 级。
     **运行**那半由 tests/runtime/assumed_size_last_dim_is_bounded.cpp 承担。)

    秩不能省 —— 源码写的是 `A(i,j)`，而 `operator()` 要求
    ``sizeof...(I) == N``。末维的值可以有界地任取 —— 因为合法源码读不到它。
    """
    from src.cpp_ir.cpp_types import CppArrayType, CppFundamentalType
    from src.abi.calling import _emit_array_derefs
    from src.cpp_ir.nodes import CppParam

    t = CppArrayType(element_type=CppFundamentalType("f2c_r8", 8),
                     extents=["lda", "0"],
                     is_assumed_size=True,
                     lower_bounds=["1", "1"])
    p = CppParam(name="a", type=t, is_void_ptr=True)
    lines: list[str] = []
    _emit_array_derefs([p], set(), lines)
    text = "\n".join(lines)

    assert "f2c::array<f2c_r8, 2>" in text, (
        "秩必须等于 Fortran 秩（源码写 A(i,j)，operator() 要求 "
        f"sizeof...(I) == N）：\n{text}")
    # 末维必须是一个有界的占位（1），不能是 0 / 空 / 无界
    assert "{lda, 1}" in text, (
        "末维必须是**有界**占位：capacity() = ∏dims 是唯一被末维影响的索引量，"
        "而它出现在视图的整数组赋值里 —— 占位无界时，即使非法源码也会越界写。"
        f"实际:\n{text}")
    assert "{lda, 0}" not in text, (
        "末维填 0 会让 capacity()=0，不是越界但也不再是占位语义；"
        f"占位取 1 才使 capacity() 退化为第一个 slab 的大小：\n{text}")


# ── 2. 唯一性：没有产出者能命名"没有末维"的 arr ─────────────────────

def test_no_producer_can_name_a_rank_less_arr():
    """`f2c::arr<T, 0>` 不可达 —— 删掉那条 escape 之后。

    它是唯一能让"无界末维"出现在生成物里的命名方式。实测：5153 个已生成
    文件里出现 0 次（`calling.py` 在它之前就特化了）。但它的**路径**是通的
    （`decl_resolution.py:291` 会把数组类型传给 `type_to_string`，结果随即被
    296 行覆盖丢弃），所以留着它就是留一条能溜进无界末维的口子。
    """
    import inspect
    from src.type_mapping import arr_type_name
    sig = inspect.signature(arr_type_name)
    assert "assumed_size" not in sig.parameters, (
        "`arr_type_name` 还留着 `assumed_size` 参数，就等于还留着"
        "`arr<T, 0>` 这条无秩命名路径。秩必须永远等于 Fortran 秩，"
        "末维永远是一个**有界占位**，而不是缺失。"
        f"实际签名: {sig}")
    # 无论怎么调，都得不到 0 秩
    assert arr_type_name("f2c_r8", 1) != "f2c::array<f2c_r8, 0>"
    assert arr_type_name("f2c_r8", 2) == "f2c::array<f2c_r8, 2>"


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
