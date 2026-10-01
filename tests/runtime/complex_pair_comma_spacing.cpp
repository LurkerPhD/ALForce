// 逗号两侧带空白的复数只能算**一个**值 —— 多吞一个 token 会让流位置单向漂移。
//
// ### 语料事实（edd 门禁 TEST 5：`zbal`/`zbal_64` 报 `End of file`）
//
// `benchmarks/lapack/TESTING/EIG/zchkbl.f:113-124` 的读入循环没有 `END=`，
// 靠 `N = 0` 哨兵退出：
//
//        10 CONTINUE
//           READ( NIN, FMT = * )N
//           IF( N.EQ.0 ) GO TO 70
//           DO 20 I = 1, N
//              READ( NIN, FMT = * )( A( I, J ), J = 1, N )
//        20 CONTINUE
//
// 参考构建读 **13 个例子、rc=0**；生成代码在第 13 个例子的 `A` 块上漂移，
// `SCALIN` 段撞 EOF，被 R64 终止。
//
// `zbal.in:326` 的中间那个值写成**逗号前带空格**：
//
//     (0.0000D+00,0.0000D+00)  (0.0000D+00 ,0.0000D+00) (0.0000D+00,0.0000D+00)
//                                   ^^^^^^^^^^^ 逗号前有空格
//
// 它被拆成两个 token：`(0.0000D+00` 与 `,0.0000D+00)`。
//
// ### 根因（`src/runtime/io.h` 的 `read_complex_pair`）
//
// 判据曾经是 `t.comma`，而它对**两种**情形都为真：
//
//     `(3.0D+00 ,4.0D+00)`  ->  `(3.0D+00` + `,4.0D+00)`   值已完整
//     `(3.0D+00, 4.0D+00)`  ->  `(3.0D+00,` + `4.0D+00)`   还差一个 token
//
// 只有「逗号出现在数字**之后**」才需要再取一个 token。`comma_after_number`
// 就是这条判据，本探针的四种写法把两侧都钉住：改错任一方向都变红。
//
// 迁自 tests/unit/test_complex_pair_comma_spacing.py（4 个测试共用一个探针，
// 此处合并为一次运行 —— 它们只差输入，判据同为 `(1,2) (3,4) (5,6)`）。
// 原探针在共享 cwd 里写固定名 `pair.in`；ctest 并行跑，故取本测试专属文件名。
#include "runtime/common.h"

#include <cstdio>

#include "check.h"

namespace {

// 一条记录三个值，无论哪种写法都必须是 (1,2) (3,4) (5,6)。
constexpr double EXP_R[3] = {1.0, 3.0, 5.0};
constexpr double EXP_I[3] = {2.0, 4.0, 6.0};

bool check_case(const char* label, const char* text) {
    // 文件名按测试取专属名：并行 ctest 共用一个 cwd，固定名会互相踩。
    const char* path = "complex_pair_comma_spacing.in";
    FILE* f = std::fopen(path, "w");
    if (!f) return false;
    std::fprintf(f, "%s\n", text);
    // 尾部留几行，避免任何读取走到输入末尾。
    std::fputs("0.0D+00 0.0D+00\n0.0D+00 0.0D+00\n0.0D+00 0.0D+00\n", f);
    std::fclose(f);

    f2c::open(8).file(path);
    f2c_c16 x{0, 0}, y{0, 0}, z{0, 0};
    { auto r = f2c::read(8); r, x, y, z; }
    f2c::close(8);
    std::remove(path);

    const f2c_c16 got[3] = {x, y, z};
    for (int i = 0; i < 3; ++i) {
        if (got[i].r != EXP_R[i] || got[i].i != EXP_I[i]) {
            std::fprintf(stderr,
                         "  %s: value %d read as (%g,%g), expected (%g,%g)\n",
                         label, i + 1, (double)got[i].r, (double)got[i].i,
                         EXP_R[i], EXP_I[i]);
            return false;
        }
    }
    return true;
}

}  // namespace

int main() {
    // 红线：`(3.0D+00 ,4.0D+00)` 只算一个值。多吞一个 token 时，第三个值会
    // 从下一条记录取 —— 实测 `zbal.in:326` 正是这个写法，漂移让第 13 个例子
    // 的 `SCALIN` 段撞 EOF。
    CHECK(check_case("space_before",
                     "(1.0D+00,2.0D+00) (3.0D+00 ,4.0D+00) (5.0D+00,6.0D+00)"));

    // 守卫（改动前就通过）：`(3.0D+00, 4.0D+00)` 只算一个值。这一形被拆成
    // `(3.0D+00,` + `4.0D+00)`：第一个 token 里逗号在**尾部**，数值在下一个
    // token —— 再取一个是对的。修法不能把它一并砍掉（`t.comma && !t.number`
    // 正是会砍坏它的写法）。
    CHECK(check_case("space_after",
                     "(1.0D+00,2.0D+00) (3.0D+00, 4.0D+00) (5.0D+00,6.0D+00)"));

    // 反向守卫：稠密形 `(1.0D+00,2.0D+00)` 本来就走 `t.second`，不能修坏。
    CHECK(check_case("dense",
                     "(1.0D+00,2.0D+00) (3.0D+00,4.0D+00) (5.0D+00,6.0D+00)"));

    // 反向守卫：`( 1.0 , 2.0 )` 两侧都有空白，也只能算一个值。
    CHECK(check_case("padded",
                     "( 1.0D+00 , 2.0D+00 ) ( 3.0D+00 , 4.0D+00 ) (5.0D+00,6.0D+00)"));

    return rt_check::done();
}
