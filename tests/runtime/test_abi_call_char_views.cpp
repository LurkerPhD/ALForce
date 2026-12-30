// Regression test for f2c::abi_call trailing hidden CHARACTER length traits
// across all array/scalar view families (farrs_view, farrs, dyn_view,
// alias_view, common_ref<fstring<N>>, bare fstring<N>[M], abi_ref), plus
// f2c::value_of non-aliasing copy semantics for common_ref and farrs_view.
//
// Reproduces NASTRAN M3-A failures at mis/ffread.cpp:402,520,
// mis/machck.cpp:170, mis/wrtmsg.cpp:249, mis/xread.cpp:253, mds/ff.cpp:350,494:
//   f2c::abi_call(F2C_ABI_PROC(k2b), a8, a, ...)
// where a8 is f2c::farrs_view<f2c::fstring<8>, 10, 1>.
#include <array>
#include <cstddef>
#include <cstring>
#include <string>

#include "runtime/common.h"
#include "runtime/array_v2.h"
#include "runtime/fortran_string.h"
#include "runtime/f2c_call_helpers.h"
#include "check.h"

namespace {

using namespace f2c;

struct CallRecord {
    const void* p0 = nullptr;
    const void* p1 = nullptr;
    f2c_len_t len0 = -1;
    f2c_len_t len1 = -1;
    char head[16]{};
};

CallRecord g_rec;

void mock_k2b_1char(void* a8, void* a, void* n, f2c_len_t a8_len) {
    g_rec = {};
    g_rec.p0 = a8;
    g_rec.p1 = a;
    g_rec.len0 = a8_len;
    (void)n;
    std::size_t copy = static_cast<std::size_t>(a8_len) < sizeof(g_rec.head)
                           ? static_cast<std::size_t>(a8_len)
                           : sizeof(g_rec.head);
    if (copy > 0) std::memcpy(g_rec.head, a8, copy);
}

void mock_2char_and_int_arr(void* c1, void* iarr, void* c2,
                            f2c_len_t c1_len, f2c_len_t c2_len) {
    g_rec = {};
    g_rec.p0 = c1;
    g_rec.p1 = c2;
    g_rec.len0 = c1_len;
    g_rec.len1 = c2_len;
    (void)iarr;
}

void test_abi_char_traits_and_calls() {
    // Trait coverage across every CHARACTER view/container family
    CHECK((f2c::detail::is_abi_char_arg_v<f2c::farrs_view<f2c::fstring<8>, 10, 1>&>));
    CHECK((f2c::detail::is_abi_char_arg_v<f2c::farrs_view<f2c::fstring<1>, 5, 1>&>));
    CHECK((f2c::detail::is_abi_char_arg_v<f2c::farrs<f2c::fstring<8>, 10, 1>&>));
    CHECK((f2c::detail::is_abi_char_arg_v<f2c::dyn_view<f2c::fstring<8>, 1, true>&>));
    CHECK((f2c::detail::is_abi_char_arg_v<f2c::dyn_view<f2c::fstring<6>, 2, false>&>));
    CHECK((f2c::detail::is_abi_char_arg_v<f2c::alias_view<f2c::fstring<4>, 1>&>));
    CHECK((f2c::detail::is_abi_char_arg_v<f2c::common_ref<f2c::fstring<12>>&>));
    CHECK((f2c::detail::is_abi_char_arg_v<f2c::fstring<5> (&)[3]>));
    CHECK(!(f2c::detail::is_abi_char_arg_v<f2c_i4 (&)[3]>));
    CHECK((f2c::detail::is_abi_char_arg_v<
           f2c::abi_ref_arg<f2c::farrs_view<f2c::fstring<8>, 10, 1>&>>));

    f2c_i4 dummy_i = 7;
    f2c_i4 dummy_n = 10;

    // 1. farrs_view<fstring<8>, 10, 1> — exact NASTRAN mis/ffread.cpp:402,520 shape
    f2c::fstring<8> buf8[10];
    buf8[0] = "NASTRAN ";
    f2c::farrs_view<f2c::fstring<8>, 10, 1> fv8(buf8);
    f2c::abi_call(mock_k2b_1char, fv8, dummy_i, dummy_n);
    CHECK(g_rec.p0 == static_cast<const void*>(buf8));
    CHECK_EQ(g_rec.len0, static_cast<f2c_len_t>(8));
    CHECK_EQ(std::string(g_rec.head, 8), std::string("NASTRAN "));

    // 1b. abi_ref(farrs_view<fstring<8>, 10, 1>)
    f2c::abi_call(mock_k2b_1char, f2c::abi_ref(fv8), dummy_i, dummy_n);
    CHECK(g_rec.p0 == static_cast<const void*>(buf8));
    CHECK_EQ(g_rec.len0, static_cast<f2c_len_t>(8));

    f2c::farrs<f2c::fstring<8>, 10, 1> fa8;
    fa8(1) = "FARRS8  ";
    f2c::abi_call(mock_k2b_1char, fa8, dummy_i, dummy_n);
    CHECK(g_rec.p0 == static_cast<const void*>(fa8.data()));
    CHECK_EQ(g_rec.len0, static_cast<f2c_len_t>(8));
    CHECK_EQ(std::string(g_rec.head, 8), std::string("FARRS8  "));

    buf8[0] = "DYN8    ";
    f2c::dyn_view<f2c::fstring<8>, 1, true> dv8(buf8, std::array<int, 1>{10});
    f2c::abi_call(mock_k2b_1char, dv8, dummy_i, dummy_n);
    CHECK(g_rec.p0 == static_cast<const void*>(buf8));
    CHECK_EQ(g_rec.len0, static_cast<f2c_len_t>(8));

    f2c::fstring<6> buf6[4];
    buf6[0] = "DYN6LB";
    f2c::dyn_view<f2c::fstring<6>, 2, false> dv6(
        buf6, std::array<int, 2>{2, 2}, std::array<int, 2>{0, -1});
    f2c::abi_call(mock_k2b_1char, dv6, dummy_i, dummy_n);
    CHECK(g_rec.p0 == static_cast<const void*>(buf6));
    CHECK_EQ(g_rec.len0, static_cast<f2c_len_t>(6));
    CHECK_EQ(std::string(g_rec.head, 6), std::string("DYN6LB"));

    f2c::fstring<4> buf4[5];
    buf4[0] = "ALV4";
    f2c::alias_view<f2c::fstring<4>, 1> av4(buf4, std::array<int, 1>{5});
    f2c::abi_call(mock_k2b_1char, av4, dummy_i, dummy_n);
    CHECK(g_rec.p0 == static_cast<const void*>(buf4));
    CHECK_EQ(g_rec.len0, static_cast<f2c_len_t>(4));
    CHECK_EQ(std::string(g_rec.head, 4), std::string("ALV4"));

    f2c::fstring<12> raw12("COMMONREF12 ");
    auto cr12 = f2c::alias<f2c::fstring<12>>(raw12);
    f2c::abi_call(mock_k2b_1char, cr12, dummy_i, dummy_n);
    CHECK(g_rec.p0 == static_cast<const void*>(raw12.data()));
    CHECK_EQ(g_rec.len0, static_cast<f2c_len_t>(12));
    CHECK_EQ(std::string(g_rec.head, 12), std::string("COMMONREF12 "));

    // Bare C array fstring<5>[3] + non-char int[3] + farrs_view<fstring<1>, 5, 1>
    f2c::fstring<5> carr5[3];
    carr5[0] = "CARR5";
    f2c_i4 iarr3[3] = {1, 2, 3};
    f2c::fstring<1> buf1[5];
    f2c::farrs_view<f2c::fstring<1>, 5, 1> fv1(buf1);
    f2c::abi_call(mock_2char_and_int_arr, carr5, iarr3, fv1);
    CHECK(g_rec.p0 == static_cast<const void*>(carr5));
    CHECK(g_rec.p1 == static_cast<const void*>(buf1));
    CHECK_EQ(g_rec.len0, static_cast<f2c_len_t>(5));
    CHECK_EQ(g_rec.len1, static_cast<f2c_len_t>(1));
}

void test_value_of_non_aliasing() {
    f2c_i4 raw_x = 42;
    auto cr_x = f2c::alias<f2c_i4>(raw_x);
    auto copy_x = f2c::value_of(cr_x);
    copy_x = 999;
    CHECK_EQ(copy_x, 999);
    CHECK_EQ(raw_x, 42);

    f2c_i4 raw_arr[4] = {10, 20, 30, 40};
    f2c::farrs_view<f2c_i4, 4, 1> fv(raw_arr);
    auto copy_arr = f2c::value_of(fv);
    copy_arr(1) = -1;
    CHECK_EQ(copy_arr(1), -1);
    CHECK_EQ(raw_arr[0], 10);
}

} // namespace

int main() {
    test_abi_char_traits_and_calls();
    test_value_of_non_aliasing();
    return rt_check::done();
}
