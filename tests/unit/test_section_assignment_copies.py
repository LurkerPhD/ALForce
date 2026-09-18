"""区段赋值必须真的搬数据 —— 不是把左值代理重新指向右值。

### 语料事实（edd 门禁 TEST 5：8 个 `dmd` 测试全灭，`xdmdeigtsts/d/c/z` × i4/i8）

`benchmarks/lapack/TESTING/EIG/dchkdmd.f90:385`：

```fortran
SINGVX(1:N) = WORK(1:N)
```

生成的 C++ 是

```cpp
singvx.slice(f2c::range{1, n}) = work.slice({1, n});
```

**这一句一个元素都不拷**（探针实测：目标数组 5 个哨兵位原封不动）。
`SINGVX` 随后被当作奇异值使用，读到的是分配器里的未初始化内存 ——
`ddmd.out` 里 `SINGVX(1) = 5.1302709958382887E-310` 正是两个相邻堆地址
被当成 double 解读的样子，于是 DGEDMD 的每一项检查都失败
（`FAILED! Something was wrong with the run.` 4608 次），失败分支里那句
暂停用的 `READ(5,*)` 耗尽输入，最后以 `Fortran runtime error: End of file`
收场。

### 根因：隐式拷贝赋值压过了受约束的模板

`slice(range)` 返回 `slice_proxy`，它有一个本该做逐元素拷贝的模板：

```cpp
template <typename SliceLike, std::enable_if_t<
    std::is_class_v<std::decay_t<SliceLike>> && ... , int> = 0>
slice_proxy& operator=(const SliceLike& src) { ... }
```

但 C++ 会**隐式生成**拷贝赋值运算符，而它是**非模板**。当右值也是
`slice_proxy` 时，非模板的精确匹配**胜过**模板所需的那一次推导 ——
走隐式版本，逐成员把 `_start`/`_count` 拷过去：左值代理从此指向右值的
内存，数据一个字节都没动。

`row_proxy`/`col_proxy`/`range_proxy` 是同一结构（同样只有
`initializer_list` / `arr<T,1>` / 标量三种 `operator=`，没有同类型重载），
所以 `a.row(i) = b.row(i)` 一样会静默失配；语料目前 0 处触发，属潜伏。

本文件钉住三件**各自独立可失败**的事：
1. `slice` 对 `slice`（语料里真实触发的那个）；
2. 反向红线：`arr` / `initializer_list` / 标量 三条**原本就正确**的路径
   不许被带坏；
3. `row`/`col`/`range` 三种代理的同类赋值（改类不改实例）。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME_INC = ROOT / "src"

_PROBE = r"""
#include "runtime/common.h"
#include <cstdio>

static int fails = 0;
static void report(const char* what, int copied, int n) {
    std::printf("%s=%d/%d\n", what, copied, n);
    if (copied != n) fails++;
}

int main() {
    const int n = 5, cap = 64;

    // ── 1. slice = slice（语料里真实触发的那个）────────────────────
    {
        f2c::arr<f2c_r8> d(0), w(0);
        d.resize(n); w.resize(cap);
        for (int i = 1; i <= cap; ++i) w(i) = 100.0 + i;
        for (int i = 1; i <= n;   ++i) d(i) = -7.0;      // 哨兵
        d.slice(f2c::range{1, n}) = w.slice({1, n});
        int c = 0;
        for (int i = 1; i <= n; ++i) if ((double)d(i) == 100.0 + i) c++;
        report("slice_from_slice", c, n);
    }
    // 同一个形状，但右值也写全 f2c::range —— 重载选择与括号无关，
    // 两种写法必须都正确（语料里两种都出现过）。
    {
        f2c::arr<f2c_r8> d(0), w(0);
        d.resize(n); w.resize(cap);
        for (int i = 1; i <= cap; ++i) w(i) = 200.0 + i;
        for (int i = 1; i <= n;   ++i) d(i) = -7.0;
        d.slice(f2c::range{1, n}) = w.slice(f2c::range{1, n});
        int c = 0;
        for (int i = 1; i <= n; ++i) if ((double)d(i) == 200.0 + i) c++;
        report("slice_from_slice_explicit", c, n);
    }

    // ── 2. 反向红线：原本就正确的三条路径 ──────────────────────────
    {
        f2c::arr<f2c_r8> d(0), src(0);
        d.resize(n); src.resize(n);
        for (int i = 1; i <= n; ++i) src(i) = 300.0 + i;
        for (int i = 1; i <= n; ++i) d(i) = -7.0;
        d.slice(f2c::range{1, n}) = src;                  // arr<T,1>
        int c = 0;
        for (int i = 1; i <= n; ++i) if ((double)d(i) == 300.0 + i) c++;
        report("slice_from_arr", c, n);
    }
    {
        f2c::arr<f2c_r8> d(0);
        d.resize(n);
        for (int i = 1; i <= n; ++i) d(i) = -7.0;
        d.slice(f2c::range{1, n}) = {1.0, 2.0, 3.0, 4.0, 5.0};   // init-list
        int c = 0;
        for (int i = 1; i <= n; ++i) if ((double)d(i) == (double)i) c++;
        report("slice_from_initlist", c, n);
    }
    {
        f2c::arr<f2c_r8> d(0);
        d.resize(n);
        for (int i = 1; i <= n; ++i) d(i) = -7.0;
        d.slice(f2c::range{1, n}) = 9.0;                   // 标量广播
        int c = 0;
        for (int i = 1; i <= n; ++i) if ((double)d(i) == 9.0) c++;
        report("slice_from_scalar", c, n);
    }

    // ── 3. row / col / range 三种代理的同类赋值（改类不改实例）──────
    {
        f2c::arr<f2c_r8, 2> d(0, 0), w(0, 0);
        d.resize(4, 4); w.resize(4, 4);
        for (int j = 1; j <= 4; ++j)
            for (int i = 1; i <= 4; ++i) w(i, j) = 100.0 * j + i;
        for (int j = 1; j <= 4; ++j)
            for (int i = 1; i <= 4; ++i) d(i, j) = -7.0;
        d.row(2) = w.row(3);                 // a(2,:) = b(3,:)
        int c = 0;
        for (int j = 1; j <= 4; ++j) if ((double)d(2, j) == 100.0 * j + 3) c++;
        report("row_from_row", c, 4);
    }
    {
        f2c::arr<f2c_r8, 2> d(0, 0), w(0, 0);
        d.resize(4, 4); w.resize(4, 4);
        for (int j = 1; j <= 4; ++j)
            for (int i = 1; i <= 4; ++i) w(i, j) = 100.0 * j + i;
        for (int j = 1; j <= 4; ++j)
            for (int i = 1; i <= 4; ++i) d(i, j) = -7.0;
        d.col(2) = w.col(4);                 // a(:,2) = b(:,4)
        int c = 0;
        for (int i = 1; i <= 4; ++i) if ((double)d(i, 2) == 100.0 * 4 + i) c++;
        report("col_from_col", c, 4);
    }
    {
        f2c::arr<f2c_r8, 2> d(0, 0), w(0, 0);
        d.resize(4, 4); w.resize(4, 4);
        for (int j = 1; j <= 4; ++j)
            for (int i = 1; i <= 4; ++i) w(i, j) = 100.0 * j + i;
        for (int j = 1; j <= 4; ++j)
            for (int i = 1; i <= 4; ++i) d(i, j) = -7.0;
        d.slice(f2c::range{2, 3}, f2c::range{1, 4}) =
            w.slice(f2c::range{1, 2}, f2c::range{1, 4});
        int c = 0;
        for (int j = 1; j <= 4; ++j)
            for (int r = 0; r < 2; ++r)
                if ((double)d(2 + r, j) == 100.0 * j + 1 + r) c++;
        report("range2d_from_range2d", c, 8);
    }

    std::printf("total_fails=%d\n", fails);
    return 0;
}
"""


@pytest.fixture(scope="module")
def probe(tmp_path_factory):
    if shutil.which("g++") is None:
        pytest.skip("needs g++")
    d = tmp_path_factory.mktemp("sliceproxy")
    cpp = d / "probe.cpp"
    cpp.write_text(_PROBE)
    exe = d / "probe"
    r = subprocess.run(
        ["g++", "-std=c++17", "-O1", "-I", str(RUNTIME_INC), str(cpp),
         "-o", str(exe), "-lpthread"],
        capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, "探针没编过：\n" + r.stderr[:3000]
    got = subprocess.run([str(exe)], cwd=d, capture_output=True, text=True,
                         timeout=120)
    assert got.returncode == 0, got.stderr[-2000:]
    return dict(ln.split("=", 1) for ln in got.stdout.splitlines()
                if "=" in ln)


def test_a_slice_assigned_from_a_slice_copies_every_element(probe):
    """红线：`d(1:n) = w(1:n)` 必须逐元素拷贝。

    走隐式拷贝赋值时一个字节都不搬：左值代理被重新指向右值的内存，
    目标数组停在自己的未初始化内存上。
    """
    assert probe["slice_from_slice"] == "5/5", (
        f"`slice = slice` 只拷对 {probe['slice_from_slice']}（期望 5/5）。\n"
        "  隐式拷贝赋值（非模板）压过了 `operator=(const SliceLike&)` 模板，\n"
        "  于是只重绑了 _start/_count。语料 dchkdmd 的 SINGVX(1:N)=WORK(1:N)\n"
        "  正是这一句，读出 5.13E-310 这种未初始化内存。")
    assert probe["slice_from_slice_explicit"] == "5/5", (
        "右值写全 `f2c::range{...}` 时也只拷对 "
        f"{probe['slice_from_slice_explicit']}（期望 5/5）—— "
        "重载选择与括号写法无关，两种写法都得对。")


def test_the_working_assignment_paths_still_work(probe):
    """反向红线：`arr` / initializer_list / 标量三条路径本来是对的。

    补同类型重载不能把它们挤掉 —— 那会让 `a(1:3) = b(1:3)*c` 这类
    常见语句改坏。
    """
    assert probe["slice_from_arr"] == "5/5", (
        f"`slice = arr` 坏了：{probe['slice_from_arr']}")
    assert probe["slice_from_initlist"] == "5/5", (
        "`slice = {...}` 坏了：" + probe["slice_from_initlist"])
    assert probe["slice_from_scalar"] == "5/5", (
        f"`slice = 标量` 坏了：{probe['slice_from_scalar']}")


def test_every_section_proxy_copies_from_its_own_kind(probe):
    """改类不改实例：`row`/`col`/`range` 是同一结构，同样必须真的搬数据。

    它们的 `operator=` 也只有 initializer_list / `arr<T,1>` / 标量三种，
    没有同类型重载 —— `a.row(i) = b.row(i)` 会落进同一个陷阱。
    语料目前 0 处触发，属潜伏，不能留给下一次。
    """
    assert probe["row_from_row"] == "4/4", (
        f"`row = row` 只拷对 {probe['row_from_row']}（期望 4/4）")
    assert probe["col_from_col"] == "4/4", (
        f"`col = col` 只拷对 {probe['col_from_col']}（期望 4/4）")


@pytest.mark.xfail(reason=(
    "二维区段是**另一个**根因：变参 slice(range, range) 返回 arr<T,N> —— "
    "一个实体化副本（array_v2.h:1190），不是代理。所以 "
    "`a(1:2,1:4) = b(1:2,1:4)` 赋给的是临时对象，一行数据都不落。"
    "语料里二维 slice 全是右值用法（16 处，0 处作左值），故本轮不修；"
    "这里留成 xfail 让缺口可见。"), strict=False)
def test_2d_section_assignment_copies(probe):
    """二维区段赋值 —— 当前**已知不工作**（见 xfail 理由）。

    与上面四个代理的拷贝赋值缺陷根因不同：这条不是隐式拷贝赋值赢了，
    而是左侧压根不是代理。修它要把变参 slice 改成返回代理，属独立改动。
    """
    assert probe["range2d_from_range2d"] == "8/8", (
        f"二维 `slice = slice` 只拷对 {probe['range2d_from_range2d']}"
        "（期望 8/8）")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
