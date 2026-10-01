// `TRIM` 必须接受 COMMON 块里的 CHARACTER。
//
// 模板实参推导不考虑用户定义的隐式转换，所以 `f2c::trim(x)` 里 x 是
// `common_ref<fstring<N>>` 时匹配不上 `fstring<N>` 重载 —— 实参根本不会被转换。
// NASTRAN-95 的 `mds/nastran.f90` 正是这个写法，用两个 COMMON CHARACTER
// 变量拼暂存文件名。
//
// 迁自 tests/unit/test_trim_accepts_a_common_character.py，有一处**形态变化**
// 要点明：原 3 个测试断言的都是「能编译」（编译失败则 returncode != 0）。
// 在 runtime 类里**编译本身就是断言** —— 编不过，ctest 就失败 —— 所以那三个
// 断言由本文件的存在来承担，无需另写 CHECK。这里另行补上运行时**取值**断言
// （原测试没有），把「编过了」升级成「编过了且算对了」。
#include "runtime/common.h"

#include <string>

#include "check.h"

namespace {
// COMMON 后备存储。生成码里由 `f2c_common::blk_` 提供，独立探针自带一个。
char blk_[256];
}  // namespace

int main() {
    // 1. NASTRAN-95 的写法：对 COMMON CHARACTER 成员做 TRIM。
    //    （编译得上，就是这条断言的全部。）
    f2c::common_ref<f2c::fstring<72>> c = {};
    int off = 0;
    c._bind(blk_, off);

    // 补强：值也要对。经 operator T& 写进去，再 TRIM 出来。
    static_cast<f2c::fstring<72>&>(c) = "AB      ";
    CHECK_EQ(f2c::trim(c), std::string("AB"));

    // 2. 另一侧：非 COMMON 的重载必须照旧能用。
    f2c::fstring<8> p = "AB      ";
    CHECK_EQ(f2c::trim(p), std::string("AB"));

    // 3. `open(...).file(trim(...))`：file() 收 const char*/fstring<N>/
    //    fstring_view，没有一个能由 std::string 转换而来 —— trim 的返回类型
    //    必须能直接接上（nastran.cpp:385 报的正是这里）。
    f2c::fstring<8> nm = "OUT.TXT ";
    f2c::open(10).file(f2c::trim(nm)).status("UNKNOWN");
    f2c::close(10);

    return rt_check::done();
}
