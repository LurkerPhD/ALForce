// 列表制导读 COMPLEX 与 END= —— 两个缺陷合起来把 `ced` 变成死循环。
//
// 语料事实（edd 门禁 TEST 5：**19 个 EIG 失败测试**里 `xeigtstc_ced_in` 及全部
// `*ed`/`*gd`/`*sb`/`*bb`/`*gbal`/`*gbak` 都超时 60s）：
//
// `build_lapack/curr/TESTING/ced.out` 有 **3,223,930 行**，尾部是 5 行一周期
// 的无限重复 —— 读取错位后循环再也读不到终止条件。
//
// 迁自 tests/unit/test_list_directed_complex_and_eof.py（3 个测试、2 个程序、
// 2 份输入，此处合并为一次运行）。
#include "runtime/common.h"

#include <cstdio>
#include <string>

#include <unistd.h>

#include "check.h"

namespace {

// Write `text` to a private temp file and return its path ("" on failure).
// A FILE-BASED unit per section, not stdin: the unit table caches the stream
// it was bound to, so two sections sharing unit 5 in one process carried the
// first section's position/EOF state into the second -- and the second's
// first READ hit EOF, calling runtime_error and ending the probe before any
// CHECK ran.  The pytest original never saw that: it built and ran a SEPARATE
// process per test.  Merging them into one probe is what made the sharing
// visible, and each section now owns its unit.
std::string write_input(const char* text) {
    char path[] = "/tmp/f2c_cxeof_XXXXXX";
    int fd = ::mkstemp(path);
    if (fd < 0) return "";
    const std::string s(text);
    if (::write(fd, s.data(), s.size()) < 0) { ::close(fd); ::remove(path); return ""; }
    ::close(fd);
    return path;
}

std::string trimmed(const f2c::fstring<8>& s) {
    std::string out(s.data(), s.capacity());
    while (!out.empty() && out.back() == ' ') out.pop_back();
    return out;
}

}  // namespace

int main() {
    // ── 1. 复数元素：两个分量都要读到，且整条记录被消费干净 ──────────
    // 用 `f2c::arr` + `f2c::ido` —— 与真实生成代码逐字一致。若写成
    // `f2c_c8 a[3]` 会走 operator,(T(&)[N])，那是**另一条**重载，测不到语料
    // 实际使用的标量路径（这正是"样本必须穿过代码路径"）。
    {
        const std::string path = write_input(
            "START\n"
            "( 1.0000E+00, 0.0000E+00)\n"
            "( 2.0000E+00, 3.0000E+00)\n"
            "( 0.0000E+00, 4.0000E+00)\n"
            "FINISH\n");
        CHECK(!path.empty());
        if (!path.empty()) {
            f2c::open(11).file(path);
            f2c::fstring<8> tag;
            f2c::read(11), tag;                // 先吃掉标记行，确认起点
            f2c::arr<f2c_c8> a(3);
            f2c::read(11),
                f2c::ido(1, 3, [&](f2c_i4 i) -> decltype(auto) { return a(i); });
            // 再读一个标记：只有把三条复数记录都消费干净，这里才拿到第二行标记。
            f2c::fstring<8> tail;
            f2c::read(11), tail;
            f2c::close(11);
            std::remove(path.c_str());

            // 每条记录 = 一个复数：`( r, i )`，`( ` / `, ` 各自是 token。
            // 读错时 a1 会像 5.6e-44 —— '(' 的字节被当成浮点。
            CHECK_EQ((double)a(1).r, 1.0);
            CHECK_EQ((double)a(1).i, 0.0);
            CHECK_EQ((double)a(2).r, 2.0);
            CHECK_EQ((double)a(2).i, 3.0);
            CHECK_EQ((double)a(3).r, 0.0);
            CHECK_EQ((double)a(3).i, 4.0);
            // 该形状的记录没有被逐条消费干净（流位置错位）时，tail 就不是
            // FINISH。
            CHECK_EQ(trimmed(tail), std::string("FINISH"));
        }
    }

    // ── 2. END= 必须能生效：列表制导分支要给成员 end_of_file 赋值 ──────
    {
        const std::string path = write_input("  5   3   7\n  9   8   6\n");
        CHECK(!path.empty());
        if (!path.empty()) {
            f2c::open(12).file(path);
            f2c_i4 n = -1, a = -1, b = -1;
            // Each read expression is scoped to its own block.  That is not
            // tidiness: the builder's destructor touches the stream, so one
            // that outlives f2c::close() re-reads a closed unit -- flaky,
            // because whether the stale read hits EOF depends on what the
            // freed FILE ended up holding.  Measured on this probe before the
            // braces were added: the same binary gave 24, 24, 0, 24, 0 over
            // five runs (`runtime_error`, exit 24).  The pytest original had
            // these scopes and built a separate process per test, so it never
            // saw it; merging the tests is what makes lifetimes observable.
            {
                auto r1 = f2c::read(12);
                r1, n, a, b;
                // 第一次读：记录里只有 3 个整数，够用 -> was_eof() 必须为假。
                CHECK(!r1.was_eof());
                CHECK_EQ((int)n, 5);
            }
            {
                auto r2 = f2c::read(12);
                r2, n, a, b;
                // 第二条记录读完就报 EOF 会让正常读取少读一条。
                CHECK(!r2.was_eof());
            }
            {
                // 第三次：文件已耗尽 -> was_eof() 必须为真，END= 才会生效。
                //
                // 这一次**必须**带 `END=`：无 handler 的 READ 撞 EOF 会按
                // gfortran 语义终止进程，进程都没了也就无从观察 was_eof()。
                // 要求 `END=` 才能观察，正是这条路径的真实契约。
                auto r3 = f2c::read(12).end(99);
                r3, n, a, b;
                // 列表制导分支若从不为成员 end_of_file 赋值（析构里那个是
                // 局部变量），was_eof() 读的正是成员 —— 于是永远为假，
                // `READ(u,*,END=n)` 永远不跳转。
                CHECK(r3.was_eof());
            }
            f2c::close(12);
            std::remove(path.c_str());
        }
    }

    return rt_check::done();
}
