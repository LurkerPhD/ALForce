// 整数组实参穿过 `[=]` lambda 时不能被 const 挡住。
//
// **最小复现（不是转述）**：语料 fixture 里 `SUMUP` 把假定大小的实参 `INT_(*)`、
// `INV(2,*)` 交给同一 module 的 `INTERN`，而整条 WRITE 的隐含 DO 被降级成
// `[=]` lambda。语料（MYSTRAN `Source/Modules/BANDIT/BANDIT_MODULE.f`）修前在
// `BANDIT_MODULE.cpp:3455` 报的就是这一行：
//
//     f2c::write(iou6, "(5X,'Criterion',34X,'Bandwidth')"),
//       f2c::ido(1, nn, [=](f2c_i4 i){ return std::make_tuple(
//         int_[(i - 1)], i,
//         F2C_ABI_MODULE(bandit_module, intern)(
//             f2c_arg(int_[(i - 1)]), inv.data(), f2c_arg(ii3), f2c_arg(ier))); });
//
//     BANDIT_MODULE.cpp:3455: error: invalid conversion from 'const void*' to 'void*'
//
// `[=]` 按值捕获 → lambda 体内 `inv` 是 **const 副本** → `inv.data()` 命中
// `const T* data() const` 重载 → 得到 `const f2c_i4*`，而 `intern` 的形参是
// `void*`。
//
// **为什么以前不出错**：`INV(2,II3)` 是显式形状，一直是 `f2c::arr`；但同一个
// 调用点旁边的 `INT(*)` 是**假定大小**，在 `97c0d79e` 之前绑成裸指针
// `f2c_i4*` —— 那种情况下调用点走 `f2c_arg(inv)`（而 `f2c_arg` 自己就
// `const_cast`），或者直接直通，都不会产生 const 限定。`97c0d79e` 把假定大小
// 也统一成 `f2c::arr`（现名 `f2c::array`，`arr` 的别名）之后，**这些调用点
// 第一次开始走 `.data()`**：
//
//     假定大小 dummy 的调用点：pre-A 6 处 → HEAD 17 处
//
// 而 `.data()` 本身带 const 重载，于是 const 就被引入了。所以修法不是给某个
// consumer 打补丁，而是：**凡是从 `f2c::arr` 取数据指针交给 void\* ABI 的地方，
// 都必须走 `f2c_arg`** —— 它存在的理由就是剥 cv 限定。
//
// 原测试只做 `-fsyntax-only`。此处**真的构造那个 const 副本并调用一个真
// callee**，验证两侧拿到的确实是同一块存储（不只是"编得过"）。
//
// 迁自 tests/unit/test_const_captured_array_actual.py 的第 2 个测试
// （test_f2c_arg_strips_const_from_a_const_array_view）。
#include "runtime/common.h"

#include <cstring>

#include "check.h"

namespace {

// 一个真 callee：把 `void*` 当 1 基 `f2c_i4` 数组读，返回首元素。
// 形参是 `void*`，与生成的 `F2C_ABI_PROC` 目标同形。
void* g_sink = nullptr;
f2c_i4 peek_first(void* p) {
    g_sink = p;
    return *static_cast<f2c_i4*>(p);
}

}  // namespace

int main() {
    // 语料里 `INV` 是**哑元**：它从 `void*` 解引用成一个非 owning 视图，
    // `_p` 指向**调用方的存储**。`[=]` 按值捕获拷贝的是视图对象本身，指针
    // 仍指向原存储 —— 所以 callee 的写回会落到调用方的数组上。用 owning
    // 数组会让捕获产生深拷贝，那就不是语料的形态了。
    f2c_i4 buf[4] = {41, 42, 0, 0};
    f2c::arr<f2c_i4, 1> a(buf, 2);   // 视图：不拥有存储

    // `[=]` 按值捕获 → 体内 `a` 是 const 副本。这正是语料里那句话的形态。
    f2c_i4 seen = 0;
    auto lam = [=](f2c_i4 i) {
        (void)i;
        // 裸 `.data()` 在这里返回 const f2c_i4*，绑不上 void* —— 必须走 f2c_arg。
        return peek_first(f2c_arg(a));
    };
    seen = lam(1);

    // 值必须真的是数组首元素（不是副本、不是别的对象）。
    CHECK_EQ((int)seen, 41);

    // 反向红线：f2c_arg 交给 callee 的必须是**同一块存储**，不是拷贝 ——
    // 否则 callee 写回的结果会丢掉（语料的 `INTERN` 就是靠这个回写 IER）。
    static_cast<f2c_i4*>(g_sink)[1] = 99;   // 槽 1 = a(2)，1 基下标 2
    CHECK_EQ((int)a(2), 99);
    CHECK_EQ((int)buf[1], 99);              // 确实是调用方那块 buffer

    return rt_check::done();
}
