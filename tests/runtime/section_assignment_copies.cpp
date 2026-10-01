// 区段赋值的**拷贝**语义 —— `d(1:n) = w(1:n)` 必须逐元素搬，不是重绑指针。
//
// 走隐式拷贝赋值时一个字节都不搬：左值代理被重新指向右值的内存，
// 目标数组停在自己的未初始化内存上。语料 `dchkdmd` 的
// `SINGVX(1:N) = WORK(1:N)` 正是这一句，读出 5.13E-310 这种未初始化内存。
//
// ## 已知缺口（**没有**断言，故意）
//
// 二维区段是**另一个**根因：变参 `slice(range, range)` 返回 `arr<T,N>` ——
// 一个实体化副本（array_v2.h:1190），不是代理。所以
// `a(1:2,1:4) = b(1:2,1:4)` 赋给的是临时对象，一行数据都不落。
// 语料里二维 slice 全是右值用法（16 处，0 处作左值），故未修。
//
// 这里**不**断言它：把当前（错误的）0/8 钉住，等于给缺陷上锁 —— 修好它反而
// 会让探针变红。缺口由本注释记录，不写成断言。原 pytest 用非严格 xfail
// 记的也是同一件事。
//
// 迁自 tests/unit/test_section_assignment_copies.py（4 个测试共用一个探针）。
#include "runtime/common.h"

#include "check.h"

namespace {

constexpr int N = 5;

// 第 1..N 个元素是否都等于 base+i。
bool copied_iota(const f2c::arr<f2c_r8>& d, int n, double base) {
    for (int i = 1; i <= n; ++i)
        if ((double)d(i) != base + i) return false;
    return true;
}

}  // namespace

int main() {
    // ── 1. slice = slice（语料里真实触发的那个）────────────────────
    {
        f2c::arr<f2c_r8> d(0), w(0);
        d.resize(N);
        w.resize(64);
        for (int i = 1; i <= 64; ++i) w(i) = 100.0 + i;
        for (int i = 1; i <= N; ++i) d(i) = -7.0;      // 哨兵
        d.slice(f2c::range{1, N}) = w.slice({1, N});
        CHECK(copied_iota(d, N, 100.0));
    }
    // 同一个形状，但右值也写全 `f2c::range` —— 重载选择与括号无关，
    // 两种写法必须都正确（语料里两种都出现过）。
    {
        f2c::arr<f2c_r8> d(0), w(0);
        d.resize(N);
        w.resize(64);
        for (int i = 1; i <= 64; ++i) w(i) = 200.0 + i;
        for (int i = 1; i <= N; ++i) d(i) = -7.0;
        d.slice(f2c::range{1, N}) = w.slice(f2c::range{1, N});
        CHECK(copied_iota(d, N, 200.0));
    }

    // ── 2. 反向红线：原本就正确的三条路径 ──────────────────────────
    {
        f2c::arr<f2c_r8> d(0), src(0);
        d.resize(N);
        src.resize(N);
        for (int i = 1; i <= N; ++i) src(i) = 300.0 + i;
        for (int i = 1; i <= N; ++i) d(i) = -7.0;
        d.slice(f2c::range{1, N}) = src;                       // arr<T,1>
        CHECK(copied_iota(d, N, 300.0));
    }
    {
        f2c::arr<f2c_r8> d(0);
        d.resize(N);
        for (int i = 1; i <= N; ++i) d(i) = -7.0;
        d.slice(f2c::range{1, N}) = {1.0, 2.0, 3.0, 4.0, 5.0};  // init-list
        CHECK(copied_iota(d, N, 0.0));
    }
    {
        f2c::arr<f2c_r8> d(0);
        d.resize(N);
        for (int i = 1; i <= N; ++i) d(i) = -7.0;
        d.slice(f2c::range{1, N}) = 9.0;                        // 标量广播
        for (int i = 1; i <= N; ++i) CHECK((double)d(i) == 9.0);
    }

    // ── 3. row / col 代理的同类赋值（改类不改实例）──────────────────
    //    这两个代理原本只有 `= slice / init-list / arr / 标量`，没有同类重载
    //    —— `a.row(i) = b.row(i)` 会落进同一个陷阱。语料目前 0 处触发，
    //    属潜伏，不能留给下一次。
    {
        f2c::arr<f2c_r8, 2> d(0, 0), w(0, 0);
        d.resize(4, 4);
        w.resize(4, 4);
        for (int j = 1; j <= 4; ++j)
            for (int i = 1; i <= 4; ++i) w(i, j) = 100.0 * j + i;
        for (int j = 1; j <= 4; ++j)
            for (int i = 1; i <= 4; ++i) d(i, j) = -7.0;
        d.row(2) = w.row(3);                                    // a(2,:) = b(3,:)
        for (int j = 1; j <= 4; ++j) CHECK((double)d(2, j) == 100.0 * j + 3);
    }
    {
        f2c::arr<f2c_r8, 2> d(0, 0), w(0, 0);
        d.resize(4, 4);
        w.resize(4, 4);
        for (int j = 1; j <= 4; ++j)
            for (int i = 1; i <= 4; ++i) w(i, j) = 100.0 * j + i;
        for (int j = 1; j <= 4; ++j)
            for (int i = 1; i <= 4; ++i) d(i, j) = -7.0;
        d.col(2) = w.col(4);                                    // a(:,2) = b(:,4)
        for (int i = 1; i <= 4; ++i) CHECK((double)d(i, 2) == 100.0 * 4 + i);
    }

    return rt_check::done();
}
