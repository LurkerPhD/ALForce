// L 编辑描述符必须真的读进 LOGICAL —— 否则 BLAS 测试器整片不跑。
//
// ### 语料事实（edd 门禁 TEST 5：BLAS `xblat2` 18 个例程 `WAS NOT TESTED`）
//
// `benchmarks/lapack/BLAS/TESTING/sblat2.f:276` 用**一条**格式读两个变量：
//
//        50 READ( NIN, FMT = 9984, END = 80 )SNAMET, LTESTT
//      9984 FORMAT( A10, L2 )
//
// 输入 `sblat2.in` 的第 11-12 列是例程开关：没读到 LOGICAL 就没有一个数值
// 测试跑起来。
//
// 两条分派链都要对：格式化（`(A10,L2)`）与列表制导（`READ(u,*)`）——
// 后者若落到末尾的 `fscanf("%s")`，token 的原始字节（`'.'`=0x2E）会被当整数
// 写进对象，所以两条都断言。
//
// 迁自 tests/unit/test_formatted_logical_read.py（6 个测试共用一个探针）。
#include "runtime/common.h"

#include <cstdio>
#include <string>

#include "check.h"

namespace {

constexpr int TRUE4 = F2C_TRUE4.val;   // 规范 .TRUE.：gfortran 1 / ifort -1

// 名字用方括号围住：裸名字里的空白看不出来，而名字域读错（少读/多读一列）
// 正是要抓的东西。
std::string bracketed(const f2c::fstring<10>& s) {
    return "[" + std::string(s.data(), 10) + "]";
}

}  // namespace

int main() {
    // 文件名带上测试名：ctest 并行共用一个 cwd，固定名会互相踩。
    const char* path = "formatted_logical_read.in";

    // L 描述符必须带宽度：翻成裸 `%d` 时宽度丢了，消费端也就无从知道该取
    // 哪几个字符；且 %d 要求 scanf 念整数，第 11 列的 'T' 转换失败。
    CHECK_EQ(f2c::fortran_format_to_scanf("(A10,L2)"), std::string("%10c%2lc"));

    FILE* f = std::fopen(path, "w");
    CHECK(f != nullptr);
    if (f) {
        std::fputs("SGEMV     T PUT F FOR NO TEST. SAME COLUMNS.\n", f);
        std::fputs("SGBMV     F PUT F FOR NO TEST. SAME COLUMNS.\n", f);
        std::fputs(".TRUE.\n", f);
        std::fputs(".FALSE.\n", f);
        std::fclose(f);
    }

    f2c::fstring<10> name;
    f2c_l4 flag{0};

    // ── 格式化链 ──────────────────────────────────────────────────────
    // 每个 read 表达式收在自己的块里：builder 的析构会碰流，跨过 close()
    // 就是 use-after-close。
    {
        f2c::open(5).file(path);
        {
            auto r = f2c::read(5, "(A10,L2)");
            r, name, flag;
        }
        CHECK_EQ(bracketed(name), std::string("[SGEMV     ]"));
        // 比对 F2C_TRUE4 而非字面量 -1：`.TRUE.` 的位模式按目标编译器不同
        // （gfortran = 1 / ifort = -1，两者都实测过）。
        CHECK_EQ((int)flag.val, TRUE4);
    }
    {
        // 读第二条前先把 flag 置成 .TRUE.：否则 `F` 读出的 0 和"根本没被写过"
        // 的初值 0 无法区分，断言就成了空样本。
        flag = F2C_TRUE4;
        auto r2 = f2c::read(5, "(A10,L2)");
        r2, name, flag;
        CHECK_EQ(bracketed(name), std::string("[SGBMV     ]"));
        // `F` 要把预置的 .TRUE. **覆写**成 0。
        CHECK_EQ((int)flag.val, 0);
    }

    // ── 列表制导链（READ(u,*)）—— 另一条分派链，同一个缺陷类 ──────────
    {
        f2c_l4 lg{0};
        {
            auto r3 = f2c::read(5);
            lg = 0;
            r3, lg;
        }
        CHECK_EQ((int)lg.val, TRUE4);
    }
    {
        f2c_l4 lg{0};
        {
            auto r4 = f2c::read(5);
            lg = F2C_TRUE4;    // 同上的理由：逼它真的覆写
            r4, lg;
        }
        CHECK_EQ((int)lg.val, 0);
    }

    f2c::close(5);
    std::remove(path);
    return rt_check::done();
}
