// 被忽略的末维必须是**有界占位**：视图的整数组赋值只能落到第一个 slab。
//
// 前提（用户给定）：**deepf2c 接收到的 Fortran 源码不存在不符合合法性的写法**。
//
// 在这个前提下，末维 extent 的每一个读者都对应一个 gfortran 明确拒绝的写法
// （实测，gfortran -std=f2018）：
//
//     a = 0.0        -> Error: The upper bound in the last dimension must
//                       appear in the reference to the assumed size array
//     b = a          -> 同上（b、a 两侧都报）
//     a(:, :) = 0.0  -> Error: Rightmost upper bound of assumed size array
//                       section not specified
//     ──────────────────────────────────────────
//     a(1:lda, 1:n)  -> OK        ← 唯一合法的整段写法
//     a(1, 2)        -> OK
//
// 所以：末维的 **extent** 是死的；末维的 **lower bound** 是活的（`operator()`
// 和 `.col()` 都读 `_lb[N-1]`）—— 这就是 `_lb.fill(1)` 有意义而
// `_dims[N-1]` 只是占位的原因。
//
// 但"死"只在**有界**的前提下成立：`capacity() = ∏ dims` 是唯一被末维影响的
// 索引量，它出现在视图的整数组赋值里。填充值为 1 时 `capacity()` 退化成
// ∏(已知维) —— 恰好是**第一个 slab** 的大小；填任意值就不是这样了。
//
// 原测试用 `g++ -fsanitize=address` **但只加 `-c`（只编译不运行）**，而 ASan
// 的越界检测是纯运行时的 —— 那个断言实际测的只是"能编译"。此处**真的运行**，
// 并用后置哨兵自证越界与否（不依赖 sanitizer）。
//
// 迁自 tests/unit/test_assumed_size_last_dim_is_bounded.py 的第 2 个测试
// （test_a_bogus_last_extent_overruns_while_the_placeholder_does_not）。
#include "runtime/common.h"

#include <array>

#include "check.h"

namespace {

// 末维占位 = 1 时 capacity() = LDA*1 = 第一个 slab 的大小。
constexpr int LDA = 5;

}  // namespace

int main() {
    // 缓冲区比 slab 大得多，其后是哨兵：整数组赋值若越过第一个 slab，
    // 哨兵会被改写 —— 这就是"有界"的可观测判据。
    f2c_r8 store[16];
    for (int i = 0; i < 16; ++i) store[i] = -1.0;

    // `A(LDA,*)` 的视图：秩 2（源码写 `A(i,j)`，`operator()` 要求
    // `sizeof...(I) == N`），末维是有界占位 1。
    f2c::array<f2c_r8, 2> a(store, std::array<int, 2>{LDA, 1});

    // 整数组赋值走 capacity() = LDA*1 = 5 —— 恰好第一个 slab。
    a = 7.0;

    // 第一个 slab 被写完。
    for (int i = 0; i < LDA; ++i) {
        CHECK_EQ(store[i], 7.0);
    }
    // 哨兵（第 5 个之后）必须一个都没被碰过。
    for (int i = LDA; i < 16; ++i) {
        CHECK_EQ(store[i], -1.0);
    }

    // 反向红线：capacity() 必须**等于** LDA 而不是别的。
    // 取 1 是界限（第一个 slab）；取 0 会让整条赋值变成空操作（上面第一组
    // CHECK 立刻失败），取任意大值会越过哨兵。
    CHECK_EQ(a.capacity(), LDA);

    return rt_check::done();
}
