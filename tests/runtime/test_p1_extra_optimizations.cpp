// Runtime unit tests for P1-extra optimizations:
//   1. _ew_* _unit()/_at_u() + slice_view / fortran_array / arr / section_view_1d / arrs_section
//   2. f2c::pow compile-time half-integer/integer fast paths + pure libm fallback
//   3. f2c::direct_1based_view for farrs and farrs_view (1-based & non-1-based)
//   4. f2c::char_value(fstring_dyn&&) zero-copy move + ternary disambiguation

#undef NDEBUG
#include <cassert>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <string>
#include <utility>

#include "runtime/common.h"

namespace {

void test_ew_unit_and_strided() {
    // 1. arr unit-stride, strided, and self-aliasing clash fallback
    f2c::arr<double, 1> a(8), b(8), c(8);
    for (int i = 1; i <= 8; ++i) {
        a(i) = static_cast<double>(i);
        b(i) = static_cast<double>(i * 10);
        c(i) = 0.0;
    }
    c = a * 2.0 + b;
    for (int i = 1; i <= 8; ++i) {
        assert(std::fabs(c(i) - (2.0 * i + 10.0 * i)) < 1e-12);
    }
    // Strided section assignment
    c({1, 7, 2}) = a({2, 8, 2}) + 1.5;
    for (int k = 0; k < 4; ++k) {
        const int dst = 1 + 2 * k;
        const int src = 2 + 2 * k;
        assert(std::fabs(c(dst) - (static_cast<double>(src) + 1.5)) < 1e-12);
    }
    // Overlapping shift (must hit clash fallback, not clobber)
    for (int i = 1; i <= 8; ++i) a(i) = static_cast<double>(i);
    a({2, 8}) = a({1, 7}) + 100.0;
    assert(std::fabs(a(1) - 1.0) < 1e-12);
    for (int i = 2; i <= 8; ++i) {
        assert(std::fabs(a(i) - (static_cast<double>(i - 1) + 100.0)) < 1e-12);
    }

    // 2. fortran_array 2D/3D slice_view unit-stride elementwise
    f2c::fortran_array<double, 3> fa, fb, fc;
    fa.resize(4, 3, 2);
    fb.resize(4, 3, 2);
    fc.resize(4, 3, 2);
    for (int k = 1; k <= 2; ++k)
        for (int j = 1; j <= 3; ++j)
            for (int i = 1; i <= 4; ++i) {
                fa(i, j, k) = i + 10.0 * j + 100.0 * k;
                fb(i, j, k) = 2.0 * i - j + 0.5 * k;
                fc(i, j, k) = 0.0;
            }
    fc(f2c::sec::all, f2c::sec::all, 2) =
        fa(f2c::sec::all, f2c::sec::all, 2) + 3.0 * fb(f2c::sec::all, f2c::sec::all, 2);
    for (int j = 1; j <= 3; ++j)
        for (int i = 1; i <= 4; ++i) {
            const double expected = (i + 10.0 * j + 200.0) + 3.0 * (2.0 * i - j + 1.0);
            assert(std::fabs(fc(i, j, 2) - expected) < 1e-12);
            assert(std::fabs(fc(i, j, 1)) < 1e-12);
        }

    // 3. farrs 2D arrs_section
    f2c::farrs<double, 4, 3, 1, 1> fs{};
    for (int j = 1; j <= 3; ++j)
        for (int i = 1; i <= 4; ++i)
            fs(i, j) = i + 10.0 * j;
    fs({1, 4}, {2, 3}) = fs({1, 4}, {2, 3}) * 2.0 + 1.0;
    for (int j = 2; j <= 3; ++j)
        for (int i = 1; i <= 4; ++i)
            assert(std::fabs(fs(i, j) - (2.0 * (i + 10.0 * j) + 1.0)) < 1e-12);
}

void test_pow_fast_paths_and_edge_cases() {
    const double x = 4.0;
    assert(std::fabs(f2c::pow(x, 0.5) - 2.0) < 1e-14);
    assert(std::fabs(f2c::pow(x, -0.5) - 0.5) < 1e-14);
    assert(std::fabs(f2c::pow(x, 1.5) - 8.0) < 1e-14);
    assert(std::fabs(f2c::pow(x, -1.5) - 0.125) < 1e-14);
    assert(std::fabs(f2c::pow(x, 2.5) - 32.0) < 1e-13);
    assert(std::fabs(f2c::pow(x, -2.5) - (1.0 / 32.0)) < 1e-14);
    assert(std::fabs(f2c::pow(x, -3.5) - (1.0 / 128.0)) < 1e-14);
    assert(std::fabs(f2c::pow(x, -4.5) - (1.0 / 512.0)) < 1e-14);
    assert(std::fabs(f2c::pow(x, 2.0) - 16.0) < 1e-14);
    assert(std::fabs(f2c::pow(x, -2.0) - 0.0625) < 1e-14);
    assert(std::fabs(f2c::pow(x, 3.0) - 64.0) < 1e-14);
    assert(std::fabs(f2c::pow(x, 0.0) - 1.0) < 1e-14);

    // Negative base with fractional exponent must still produce NaN via libm
    const double neg = -4.0;
    assert(std::isnan(f2c::pow(neg, 0.5)));
    assert(std::isnan(f2c::pow(neg, -1.5)));

    // Float overloads
    const float xf = 9.0f;
    assert(std::fabs(f2c::pow(xf, 0.5f) - 3.0f) < 1e-6f);
    assert(std::fabs(f2c::pow(xf, -1.5f) - (1.0f / 27.0f)) < 1e-6f);
    assert(std::isnan(f2c::pow(-9.0f, 0.5f)));

    // Non-constant runtime exponent (libm pure path)
    volatile double e_var = 1.75;
    const double e = e_var;
    assert(std::fabs(f2c::pow(x, e) - std::pow(x, e)) < 1e-13);
    volatile float ef_var = 1.25f;
    const float ef = ef_var;
    assert(std::fabs(f2c::pow(xf, ef) - std::pow(xf, ef)) < 1e-5f);
}

void test_direct_1based_view_farrs() {
    // 1-based farrs: zero-copy const reference
    f2c::farrs<double, 3, 2, 1, 1> f1{};
    f1(1, 1) = 11.0;
    f1(3, 2) = 32.0;
    decltype(auto) v1 = f2c::direct_1based_view(f1);
    assert(&v1 == &f1);
    assert(v1(1, 1) == 11.0 && v1(3, 2) == 32.0);

    // Non-1-based farrs: re-indexed to 1-based view over the same storage
    f2c::farrs<int, 3, 0> f0{};
    f0(0) = 10;
    f0(1) = 20;
    f0(2) = 30;
    decltype(auto) v0 = f2c::direct_1based_view(f0);
    assert(v0(1) == 10 && v0(2) == 20 && v0(3) == 30);
    assert(v0.data() == f0.data());

    // farrs_view: 1-based and non-1-based
    double raw[4] = {1.0, 2.0, 3.0, 4.0};
    f2c::farrs_view<double, 4, 1> fv1(raw);
    decltype(auto) vv1 = f2c::direct_1based_view(fv1);
    assert(&vv1 == &fv1);
    assert(vv1(4) == 4.0);

    f2c::farrs_view<double, 4, -1> fvm1(raw);
    decltype(auto) vvm1 = f2c::direct_1based_view(fvm1);
    assert(vvm1(1) == 1.0 && vvm1(4) == 4.0);
    assert(vvm1.data() == raw);
}

void test_char_value_fstring_dyn_zero_copy() {
    // Heap-allocated string well above SSO threshold
    std::string payload(256, 'x');
    payload[0] = 'A';
    payload[255] = 'Z';

    f2c::fstring_dyn s(payload);
    const char* orig_ptr = s.data();
    // Moving through char_value(fstring_dyn&&) into fstring_dyn must steal buffer
    f2c::fstring_dyn moved(f2c::char_value(std::move(s)));
    assert(moved.data() == orig_ptr);
    assert(moved.size() == 256);
    assert(moved.data()[0] == 'A' && moved.data()[255] == 'Z');

    // Ternary disambiguation: present ? char_value(x) : std::string()
    f2c::fstring_dyn a(std::string("hello"));
    bool flag = true;
    std::string t1 = flag ? f2c::char_value(f2c::fstring_dyn(a)) : std::string("fallback");
    assert(t1 == "hello");
    flag = false;
    std::string t2 = flag ? f2c::char_value(f2c::fstring_dyn(a)) : std::string("fallback");
    assert(t2 == "fallback");

    // std::string&& overload + fortran_char / fstring_dyn concat chain
    f2c::fortran_char acc;
    acc = std::string("");
    for (int i = 0; i < 64; ++i) {
        acc = f2c::fstring_dyn(f2c::char_value(acc + std::string("ab")));
    }
    assert(acc.len() == 128);
    assert(acc.data()[0] == 'a' && acc.data()[127] == 'b');

    // f2c::repeat single-char (memset) and multi-char (doubling memcpy)
    assert(f2c::repeat("a", 0).empty());
    assert(f2c::repeat("z", 1024) == std::string(1024, 'z'));
    assert(f2c::repeat("abc", 5) == "abcabcabcabcabc");
    assert(f2c::repeat("xy", 1) == "xy");
}

}  // namespace

int main() {
    test_ew_unit_and_strided();
    test_pow_fast_paths_and_edge_cases();
    test_direct_1based_view_farrs();
    test_char_value_fstring_dyn_zero_copy();
    std::cout << "test_p1_extra_optimizations: PASS\n";
    return 0;
}
