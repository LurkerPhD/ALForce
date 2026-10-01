// 列表读取必须**丢弃当前记录剩余部分** —— 每个 READ 语句吃一整条记录。
//
// 语料现场（eddO/eddP 的 benchmark 挂起，`TESTING/sec.out` 无界写出 ~4GB/分钟）：
//
//     MAIN -> schkee_ -> schkec_ -> sget40_ -> sgemm_
//
// `sget40` 的循环靠读到哨兵 `0 0 0` 退出，但永远读不到，于是把整个 `sec.in`
// 吃完后在 EOF 处空转。用 gdb 断在 `sget40` 上实测：**190 万次迭代**、
// 无界写出。
//
// 迁自 tests/unit/test_list_directed_discards_the_record.py（3 个独立程序 +
// 3 份输入，此处合并为一次运行，判据不变）。
#include "runtime/common.h"

#include <cstdio>
#include <string>

#include <unistd.h>

#include "check.h"

namespace {

bool feed(const char* text) {
    char path[] = "/tmp/f2c_discard_XXXXXX";
    int fd = ::mkstemp(path);
    if (fd < 0) return false;
    const std::string s(text);
    if (::write(fd, s.data(), s.size()) < 0) {
        ::close(fd);
        ::remove(path);
        return false;
    }
    ::close(fd);
    if (!std::freopen(path, "r", stdin)) {
        ::remove(path);
        return false;
    }
    ::remove(path);
    return true;
}

std::string fmt4(int a, int b, int c, int d) {
    char buf[64];
    std::snprintf(buf, sizeof buf, "%d %d %d %d", a, b, c, d);
    return buf;
}

}  // namespace

int main() {
    // 1. 四条 `READ(5,*) x`、四条记录 -> 必须得到每条的**第一个**值。
    //    gfortran 在同一夹具上实测 `1 4 7 10`；修复前实测 `1 2 3 4` ——
    //    只取下一个 token，把记录的剩余部分留在了流里。
    const bool ok1 = feed("1 2 3\n4 5 6\n7 8 9\n10 11 12\n");
    CHECK(ok1);   // a failed feed must be RED, not a skipped block
    if (ok1) {
        int a = -1, b = -1, c = -1, d = -1;
        f2c::read(5), a;
        f2c::read(5), b;
        f2c::read(5), c;
        f2c::read(5), d;
        CHECK_EQ(fmt4(a, b, c, d), std::string("1 4 7 10"));
    }

    // 2. 反向红线：读满整条记录的 READ 不得再跳过一条记录。输入列表与记录
    //    **等宽**（两条记录、每条三个数、列表三项），读取已经停在换行处，
    //    丢弃动作无事可做 —— 多跳一条会把 `4 5 6` 整个吞掉。
    const bool ok2 = feed("1 2 3\n4 5 6\n");
    CHECK(ok2);
    if (ok2) {
        int a = -1, b = -1, c = -1, d = -1, e = -1, f = -1;
        f2c::read(5), a, b, c;
        f2c::read(5), d, e, f;
        char buf[64];
        std::snprintf(buf, sizeof buf, "%d %d %d %d %d %d", a, b, c, d, e, f);
        CHECK_EQ(std::string(buf), std::string("1 2 3 4 5 6"));
    }

    // 3. 语料形状：`sec.in` 的读取循环必须终止、案例数正确、矩阵行不错位。
    //    内联夹具是 `sec.in` 那个循环的最小复现，行为与语料**逐点相同**：
    //    起头 `READ( NIN, FMT = * )N`（sget37.f:170）读一条**三数记录**
    //    （`sec.in` 的 `   8   7   2`），列表只有一项 —— 剩余字段若漏进下一条
    //    READ，矩阵行读到的就是别的记录的第一个 token，循环于是读不到
    //    `0 0 0` 哨兵。
    //
    //    迭代上界是**为了不挂住探针**：真正的失败形态是永久自旋，探针必须
    //    报 SPIN 而不是吊死 ctest。
    const bool ok3 = feed("3 1 3\n1 2 3\n4 5 6\n7 8 9\n0 0 0\n");
    CHECK(ok3);
    if (ok3) {
        std::string out;
        long cases = 0, iters = 0;
        for (;;) {
            if (++iters > 64) {
                out += "SPIN iters=" + std::to_string(iters);
                break;
            }
            int n = -1;
            f2c::read(5), n;                 // sget37.f:170
            if (n == 0) break;               // the `0 0 0` sentinel
            if (n != 3) {
                out += "FIXTURE n=" + std::to_string(n);
                break;
            }
            ++cases;
            for (int i = 0; i < n; ++i) {
                double a = -1, b = -1, c = -1;
                f2c::read(5), a, b, c;       // sget36.f:147
                char row[64];
                std::snprintf(row, sizeof row, "row %d %.0f %.0f %.0f ",
                              i, a, b, c);
                out += row;
            }
        }
        if (out.find("SPIN") == std::string::npos
                && out.find("FIXTURE") == std::string::npos) {
            out += "DONE cases=" + std::to_string(cases);
        }
        CHECK_EQ(out, std::string("row 0 1 2 3 row 1 4 5 6 row 2 7 8 9 "
                                  "DONE cases=1"));
    }

    return rt_check::done();
}
