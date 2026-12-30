// Regression test for internal WRITE (f2c::sprintf / sprintf_builder and
// sprintf_list_builder) receiving f2c::common_ref<T> values — e.g. elements of
// farrs_view / dyn_view / alias_view or COMMON/EQUIVALENCE scalars.
//
// Provenance: MYSTRAN GP_FORCE_BALANCE_PROC.cpp:208
//   f2c::array<f2c_r8, 1, f2c::ext<6, 1>> max_abs_pct(static_cast<f2c_r8*>(_p));
//   f2c::sprintf(char_pct(i), "(1ES12.2,'%')"), max_abs_pct(i);
// In sprintf_builder::operator,, is_common_ref<T> was checked at the bottom
// AFTER spec_idx++ and _sprintf_spec_mismatch<T>(spec), so _sprintf_spec_mismatch
// treated common_ref<double> as a type mismatch, set err_met = true, and
// silently dropped the number ("            %" instead of "    2.37E-09%"),
// breaking 85/488 MYSTRAN decks.  In sprintf_list_builder::operator,,
// common_ref<double> was not unwrapped at all and fell through to (int)val.

#include <cassert>
#include <cmath>
#include <iostream>
#include <string>

#include "runtime/common.h"

namespace {

template <size_t N>
std::string str_of(const f2c::fstring<N>& s) {
    return std::string(s.data(), s.capacity());
}

void test_sprintf_formatted_common_ref() {
    // 1. Exact MYSTRAN GP_FORCE_BALANCE_PROC pattern: farrs_view<double> element
    double pct_buf[6] = {2.37e-9, 6.15e-12, 0.0, 12.5, -3.5e2, 1.0};
    f2c::array<f2c_r8, 1, f2c::ext<6, 1>> max_abs_pct(pct_buf);
    f2c::fstring<13> out1;
    f2c::sprintf(out1, "(1ES12.2,'%')"), max_abs_pct(1);
    const std::string s1 = str_of(out1);
    assert(s1.find("2.37E-09%") != std::string::npos);

    // 2. Multiple common_ref items in one formatted sprintf (verifies spec_idx
    //    is not double-consumed and no err_met short-circuit occurs)
    f2c::fstring<40> out2;
    f2c::sprintf(out2, "(2(1ES12.2,'%'))"), max_abs_pct(1), max_abs_pct(2);
    const std::string s2 = str_of(out2);
    assert(s2.find("2.37E-09%") != std::string::npos);
    assert(s2.find("6.15E-12%") != std::string::npos);

    // 3. dyn_view<double, 1> and alias_view<double, 1> elements
    auto dv = f2c::view<f2c_r8>(pct_buf, 6);
    f2c::fstring<13> out3;
    f2c::sprintf(out3, "(1ES12.2,'%')"), dv(1);
    assert(str_of(out3).find("2.37E-09%") != std::string::npos);

    auto av = f2c::alias_arr<f2c_r8, 1>(pct_buf, std::array<int, 1>{6});
    f2c::fstring<13> out4;
    f2c::sprintf(out4, "(1ES12.2,'%')"), av(2);
    assert(str_of(out4).find("6.15E-12%") != std::string::npos);

    // 4. COMMON/EQUIVALENCE scalars of int, double, logical, complex, fstring<N>
    alignas(16) char raw[64] = {};
    auto cr_i = f2c::alias<f2c_i4>(raw);
    cr_i = 42;
    f2c::fstring<10> out_i;
    f2c::sprintf(out_i, "(I6)"), cr_i;
    assert(str_of(out_i).find("    42") != std::string::npos);

    auto cr_l = f2c::alias<f2c_l4>(raw + 8);
    cr_l = 1;
    f2c::fstring<4> out_l;
    f2c::sprintf(out_l, "(L2)"), cr_l;
    assert(str_of(out_l).find(" T") != std::string::npos);

    auto cr_c = f2c::alias<f2c_c8>(raw + 16);
    cr_c = f2c_c8{1.5f, -2.5f};
    f2c::fstring<24> out_c;
    f2c::sprintf(out_c, "(2F6.2)"), cr_c;
    const std::string sc = str_of(out_c);
    assert(sc.find("1.50") != std::string::npos && sc.find("-2.50") != std::string::npos);

    auto cr_s = f2c::alias<f2c::fstring<4>>(raw + 32);
    cr_s = "ABCD";
    f2c::fstring<8> out_s;
    f2c::sprintf(out_s, "(A4)"), cr_s;
    assert(str_of(out_s).substr(0, 4) == "ABCD");

    // 5. Whole farrs_view passed to formatted sprintf
    f2c::fstring<32> out_arr;
    f2c::sprintf(out_arr, "(2F6.1)"), f2c::array<f2c_r8, 1, f2c::ext<2, 1>>(pct_buf + 3);
    const std::string sa = str_of(out_arr);
    assert(sa.find("12.5") != std::string::npos && sa.find("-350.0") != std::string::npos);
}

void test_sprintf_list_directed_common_ref() {
    double vals[2] = {3.25, -7.5};
    f2c::array<f2c_r8, 1, f2c::ext<2, 1>> fv(vals);
    f2c::fstring<48> out;
    f2c::sprintf(out), fv(1);
    const std::string s = str_of(out);
    // Must format as floating-point (3.25), NOT truncated to int "3"
    assert(s.find("3.25") != std::string::npos);

    alignas(16) char raw[32] = {};
    auto cr_s = f2c::alias<f2c::fstring<5>>(raw);
    cr_s = "HELLO";
    f2c::fstring<16> out_s;
    f2c::sprintf(out_s), cr_s;
    assert(str_of(out_s).find("HELLO") != std::string::npos);
}

}  // namespace

int main() {
    test_sprintf_formatted_common_ref();
    test_sprintf_list_directed_common_ref();
    std::cout << "test_sprintf_common_ref: PASS\n";
    return 0;
}
