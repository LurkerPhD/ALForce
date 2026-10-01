// 稠密复数 `(-6.0,-6.0)`：两个分量在**同一个 token** 里，不许去读下一个 token。
//
// ### 语料事实（`ced` 的 CSX 段读穿输入，CVX 段整个没跑）
//
// `benchmarks/lapack/TESTING/EIG/ced.in` 的 CSX 段用**两种**复数写法：
//
//     ( 5.0000E+00, 9.0000E+00)      ← 逗号后有空格：三个 token
//     (-6.0000E+00,-6.0000E+00)      ← 逗号后紧跟负号：**一个** token
//
// R60 加的 `read_complex_pair` 把「逗号之后」一律当成**下一个 token**：
//
//     if (*q == ',') { t.comma = true; *q = '\0'; break; }   // 后半段被丢弃
//     ...
//     if (t.comma) { if (!_cx_take(fp, t)) return -1; }      // 去读下一个 token
//
// 于是稠密形式：
//
//     * 实部读对（`-6`），
//     * 虚部去读**下一个 token** —— 那已经是下一条记录的实部（`-7`）。
//
// 最小复现（本探针钉住的行为）：
//
//     输入                           实测        应为
//     ( 5.0000E+00, 9.0000E+00)     (5,9)       (5,9)      ok
//     (-6.0000E+00,-6.0000E+00)     (-6,-7)     (-6,-6)    BUG
//     (-7.0000E+00,-7.0000E+00)     (-7,-2?)    (-7,-7)    BUG
//     (-1.0000E+00,-2.0000E+00)     ...         (-1,-2)    BUG
//
// 每条记录多吃一个 token，第 11 条起整体错位，最终把输入读穿。
//
// 迁自 tests/unit/test_dense_complex_pair.py，合并了它的第 1、3 个测试：
// 后者用的输入与前者相同、断言 a4 也与前者重复（它的独立价值只在注释里
// 说明「修稠密形式时不许顺手多吃一条」），故作为一个 CHECK 保留。
#include "runtime/common.h"

#include <cstdio>
#include <cstring>
#include <string>

#include <unistd.h>

#include "check.h"

// 与真实生成代码逐字一致：`f2c::read(u), f2c::ido(...)`。
// 写成 `f2c_c8 a[4]` 会走 operator,(T(&)[N]) —— 那是**另一条**重载。
static bool read_four(const char* input, f2c::arr<f2c_c8>& a) {
    // Unit 5 IS stdin (unit_manager.h: `u5.fp = stdin`), and it is bound once
    // at init, so re-pointing stdin re-points the unit.  A temp file is used
    // because ctest gives the probe /dev/null on stdin — the tests need three
    // different inputs in one run.
    char path[] = "/tmp/f2c_dense_XXXXXX";
    int fd = ::mkstemp(path);
    if (fd < 0) return false;
    if (::write(fd, input, std::strlen(input)) < 0) { ::close(fd); ::remove(path); return false; }
    ::close(fd);
    if (!std::freopen(path, "r", stdin)) { ::remove(path); return false; }
    std::remove(path);

    f2c::read(5), f2c::ido(1, 4, [&](f2c_i4 i) -> decltype(auto) { return a(i); });
    return true;
}

static bool is(const f2c::arr<f2c_c8>& a, int i, double r, double im) {
    return a(i).r == r && a(i).i == im;
}

int main() {
    // ced.in 的 CSX 段原样：第 2、3 条是稠密写法。
    static const char* DENSE =
        "( 5.0000E+00, 9.0000E+00)\n"
        "(-6.0000E+00,-6.0000E+00)\n"
        "(-7.0000E+00,-7.0000E+00)\n"
        "(-1.0000E+00,-2.0000E+00)\n";

    f2c::arr<f2c_c8> a(4);
    CHECK(read_four(DENSE, a));

    // 红线：`(-6.0,-6.0)` 是一个 token，虚部必须从**它自己**里取。
    // 旧行为是虚部去读下一个 token —— 实测 a2=(-6,-7)，`-7` 是**下一条
    // 记录**的实部。
    CHECK(is(a, 2, -6.0, -6.0));
    CHECK(is(a, 3, -7.0, -7.0));
    // 反向红线：修稠密形式时**不许**顺手多吃一条 —— 第 4 条（也是稠密写法）
    // 必须完好。把虚部从同一个 token 里取之后，最容易犯的错是"再补一次
    // `_cx_take`"，那会让每条记录消费两个 token 的**值**，把下一条吃掉。
    CHECK(is(a, 4, -1.0, -2.0));
    // 第一条是稀疏写法，回归：不许把它改坏。
    CHECK(is(a, 1, 5.0, 9.0));

    // 四种合法写法必须等价（F2018 12.11.5）—— 这是 `read_complex_pair`
    // 的存在理由。
    static const char* FOUR_FORMS =
        "( 1.0, 2.0)\n(1.0,2.0)\n1.0,2.0\n( 1.0 , 2.0 )\n";
    f2c::arr<f2c_c8> b(4);
    CHECK(read_four(FOUR_FORMS, b));
    for (int i = 1; i <= 4; ++i) CHECK(is(b, i, 1.0, 2.0));

    return rt_check::done();
}
