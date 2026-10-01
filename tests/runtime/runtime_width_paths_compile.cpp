// 生成器**两种宽度**都会发射的运行库路径必须都能编译。
//
// 依赖 flag 的类型别名已被显式宽度取代（f2c_i4/f2c_i8、f2c_r4/f2c_r8 …），
// 于是生成码自己写宽度。这个探针把生成器实际发射的那批调用按 `f2c_i4` 与
// `f2c_i8` **各实例化一次** —— 编译得过就是断言本身（runtime 类里编不过 =
// ctest 失败）。
//
// 为什么两种宽度都要：默认宽度那条一直没坏，所以**只有显式的 8 字节实例化**
// 才能证明重载集是完整的 —— 这正是反复回归的那一处。
//
// 还有一个历史伤：`len_trim` 曾只认部分 CHARACTER 形状。LAPACK 的 XERBLA 有
// `CHARACTER*(*) SRNAME`（→ fstring_view）和 `COMMON CHARACTER*32`
// （→ common_ref<fstring<32>>），两者都没有重载，518 个 LAPACK 翻译单元以
// "no matching function for call to len_trim<f2c_i4>(...)" 编不过。
//
// 迁自 tests/unit/test_runtime_width_paths_compile.py 的
// test_default_width_paths_compile / test_eight_byte_width_paths_compile ——
// 原是两个测试各编一份（只差 typedef），此处用**模板函数**一次覆盖两宽度。
#include "runtime/common.h"

#include "check.h"

namespace {

// 生成器发射的调用序列，按宽度参数化（原文件是文本替换 `W` -> typedef）。
template <typename W>
W body() {
    using COMMONINT = f2c::common_ref<W>;
    using COMMONCHAR = f2c::common_ref<f2c::fstring<8>>;

    f2c::fstring<8> s;
    s = "AB CD   ";
    // A COMMON member is bound to block storage at base+offset (that is what
    // F2C_COMMON does), not constructed from a value.
    alignas(64) char block[256] = {};
    int off = 0;
    COMMONINT ci;
    ci._bind(block, off);
    COMMONCHAR cc;
    cc._bind(block, off);
    ci = 7;
    cc = "HELLO   ";

    W a1 = f2c::len<W>(s);
    W a2 = f2c::len_trim<W>(s);
    W a3 = f2c::ichar<W>('A');
    W a4 = f2c::index<W>(s, "CD");
    W a5 = f2c::index<W>(cc, "LL");

    char srname_buf[8] = {'A', 'B', ' ', ' ', ' ', ' ', ' ', ' '};
    f2c::fstring_view sv(srname_buf, sizeof(srname_buf));
    W a9 = f2c::len_trim<W>(sv);
    W a10 = f2c::len_trim<W>(cc);

    // The numeric inquiry intrinsics a PARAMETER is built from.  LAPACK
    // writes `safmin = real(radix(0._wp),wp)**max(minexponent(0._wp)-1, ...)`
    // and the whole PARAMETER was silently dropped when these resolved to
    // nothing, leaving bare `safmin` references that do not compile.
    W q1 = f2c::model_radix(0.0f);
    W q2 = f2c::model_digits(0.0f);
    W q3 = f2c::model_precision(0.0f);
    W q4 = f2c::model_range(0.0f);
    W q5 = f2c::model_minexponent(0.0f);
    W q6 = f2c::model_maxexponent(0.0f);
    W a6 = f2c::nint<W>(2.7);
    W a7 = f2c::floor<W>(2.7);
    W a8 = f2c::ceiling<W>(2.7);

    // The bit family must be instantiable with the width named explicitly --
    // that is what makes ISHFT(1,31) a 64-bit shift under -i8 rather than a
    // signed 32-bit overflow.
    W s1 = f2c::ishft<W>(W(1), 31);
    W s2 = f2c::bit_iand<W>(W(7), W(3));
    W s3 = f2c::bit_ior<W>(W(1), W(2));
    W s4 = f2c::bit_ieor<W>(W(3), W(1));
    W s5 = f2c::bit_and<W>(W(6), W(3));
    W s6 = f2c::bit_or<W>(W(4), W(1));
    W s7 = f2c::bit_xor<W>(W(5), W(1));
    W s8 = f2c::bit_not<W>(W(0));

    W b1 = f2c::ishft(ci, 2);
    W b2 = f2c::bit_not(ci);
    W b3 = f2c::bit_and(ci, 3);
    W b4 = f2c::bit_or(ci, 3);
    W b5 = f2c::bit_xor(ci, 3);
    W b6 = f2c::bit_iand(ci, 3);
    W b7 = f2c::bit_ior(ci, 3);
    W b8 = f2c::bit_ieor(ci, 3);
    W b9 = f2c::ibclr(ci, 1);
    W b10 = f2c::ibset(ci, 1);
    f2c_l4 b11 = f2c::btest(ci, 1);

    return a1 + a2 + a3 + a4 + a5 + a6 + a7 + a8 + a9 + a10
           + q1 + q2 + q3 + q4 + q5 + q6
           + s1 + s2 + s3 + s4 + s5 + s6 + s7 + s8
           + b1 + b2 + b3 + b4 + b5 + b6 + b7 + b8 + b9 + b10 + W(b11);
}

}  // namespace

int main() {
    // 默认宽度（f2c_i4）。这个调用本身就是断言：编不过则 ctest 失败。
    const f2c_i4 t4 = body<f2c_i4>();
    CHECK(t4 != 0);

    // 8 字节宽度（f2c_i8）—— 反复回归的那一处。
    const f2c_i8 t8 = body<f2c_i8>();
    CHECK(t8 != 0);

    return rt_check::done();
}
