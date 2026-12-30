// Runtime test for lightweight POD f2c::dyn_view<T, R, OneBased> (returned by
// f2c::view and f2c::view_lb) and multi-dim f2c::alias_view subscript dispatch,
// verifying API compatibility, C3 strict-aliasing safety, and unaligned access.

#include "runtime/common.h"

#include <cassert>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <type_traits>

static int g_checks = 0;
static int g_fails = 0;

#define CHK(cond) do {                                                     \
    ++g_checks;                                                            \
    if (!(cond)) {                                                         \
        ++g_fails;                                                         \
        std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
    }                                                                      \
} while (0)

__attribute__((noinline))
static void write_int_bits(void* p, int n, int32_t val) {
    auto v = f2c::view<int32_t>(p, n);
    for (int i = 1; i <= n; ++i) v(i) = val;
}

__attribute__((noinline))
static float c3_type_pun_same_tu(void* raw) {
    auto f = f2c::view<float>(raw, 2, 2);
    auto iv = f2c::view<int32_t>(raw, 2, 2);
    f(1, 2) = 1.0f;
    int32_t three_bits = 0;
    float three = 3.0f;
    std::memcpy(&three_bits, &three, sizeof(three_bits));
    iv(1, 2) = three_bits;
    return f(1, 2);
}

__attribute__((noinline))
static float c3_alias_view_multidim_pun(void* raw) {
    auto f = f2c::alias_arr<float, 2>(raw, {2, 2});
    auto iv = f2c::alias_arr<int32_t, 2>(raw, {2, 2});
    f(2, 1) = 1.0f;
    int32_t bits = 0;
    float val = 7.5f;
    std::memcpy(&bits, &val, sizeof(bits));
    iv(2, 1) = bits;
    return f(2, 1);
}

static void dummy_callee(void* p, double* out) {
    *out = static_cast<double*>(p)[2];
}

int main() {
    // 1. POD / triviality & compact footprint (EBO for OneBased == true)
    static_assert(std::is_trivially_destructible_v<f2c::dyn_view<double, 1, true>>);
    static_assert(std::is_trivially_destructible_v<f2c::dyn_view<double, 3, true>>);
    static_assert(std::is_trivially_destructible_v<f2c::dyn_view<double, 3, false>>);
    static_assert(std::is_trivially_copy_constructible_v<f2c::dyn_view<double, 3, true>>);
    static_assert(sizeof(f2c::dyn_view<double, 1, true>) <= 16);
    static_assert(sizeof(f2c::dyn_view<double, 2, true>) <= 16);
    static_assert(sizeof(f2c::dyn_view<double, 3, true>) <= 24);

    // 2. Basic 1D/2D/3D indexing, view_lb, negative-extent normalization
    double buf[24];
    for (int i = 0; i < 24; ++i) buf[i] = static_cast<double>(i + 1);
    double buf2[24] = {};

    auto v2 = f2c::view<double>(buf, 3, 4);
    auto v2_dst = f2c::view<double>(buf2, 3, 4);
    auto v2_lb = f2c::view_lb<double>(buf, f2c::dims(3, 4), f2c::dims(0, -1));
    auto v3 = f2c::view<double>(buf, 2, 3, 4);
    auto v_neg = f2c::view<double>(buf, -5, 4);

    CHK(v2.data() == buf);
    CHK(&v2 == buf);
    CHK(f2c_arg(v2) == static_cast<void*>(buf));
    CHK(v2.extent(0) == 3 && v2.extent(1) == 4);
    CHK(v2.lbound(0) == 1 && v2.lbound(1) == 1);
    CHK(v2.ubound(0) == 3 && v2.ubound(1) == 4);
    CHK(v2.size() == 12 && v2.rank() == 2 && v2.contiguous());
    CHK(v2(2, 3) == 8.0);
    CHK(v2(int64_t{2}, int64_t{3}) == 8.0);
    CHK(v2_lb.lbound(0) == 0 && v2_lb.lbound(1) == -1);
    CHK(v2_lb.ubound(0) == 2 && v2_lb.ubound(1) == 2);
    CHK(v2_lb(1, 1) == 8.0);
    CHK(v3(2, 3, 4) == 24.0);
    CHK(v3(1, 2, 3) == 15.0);
    CHK(v_neg.extent(0) == 0 && v_neg.size() == 0);

    // 3. abi_call / f2c_arg
    double got = 0.0;
    f2c::abi_call(dummy_callee, v2, &got);
    CHK(got == 3.0);

    // 4. Whole-array assignment, elementwise ops, view-to-view element copy
    v2_dst = v2 * 2.0 + 1.0;
    CHK(v2_dst(2, 3) == 17.0);
    v2_dst += v2;
    CHK(v2_dst(2, 3) == 25.0);
    v2_dst = 5.0;
    CHK(v2_dst(1, 1) == 5.0 && v2_dst(3, 4) == 5.0);
    v2_dst = v2;
    CHK(v2_dst.data() == buf2);
    CHK(v2_dst(2, 3) == 8.0);

    // 5. value_of produces owning copy (mutating copy does not touch buf)
    auto copy_v2 = f2c::value_of(v2);
    copy_v2(2, 3) = -999.0;
    CHK(v2(2, 3) == 8.0);

    // 6. direct_1based_view & omp_array_reduction_view
    const auto& d1_same = f2c::direct_1based_view(v2);
    CHK(d1_same(2, 3) == 8.0);
    auto d1_lb = f2c::direct_1based_view(v2_lb);
    CHK(d1_lb.lbound(0) == 1 && d1_lb.lbound(1) == 1 && d1_lb(2, 3) == 8.0);
    double rbuf[12] = {};
    auto rv = f2c::omp_array_reduction_view(v2_lb, rbuf);
    rv(1, 1) = 42.0;
    CHK(rbuf[7] == 42.0);

    // 7. Sections, slices, slice_span_1d, and intrinsics
    auto sec = v2({1, 2}, f2c::sec::all);
    auto sa = sec.to_arr();
    CHK(sa.size() == 8 && sa(1) == 1.0 && sa(2) == 2.0 && sa(3) == 4.0);
    auto sp = f2c::slice_span_1d(v2, f2c::sec::all, 2);
    CHK(sp.ok && sp.n == 3 && sp.step == 1 && sp.p[0] == 4.0);
    CHK(f2c::sum(v2) == 78.0);
    CHK(f2c::maxval(v2) == 12.0);
    auto tr = f2c::transpose(v2);
    CHK(tr.extent(0) == 4 && tr.extent(1) == 3 && tr(3, 2) == 8.0);

    // 8. Fixed-len string array view + len()
    f2c::fstring<4> sbuf[2];
    sbuf[0] = "ABCD";
    sbuf[1] = "WXYZ";
    auto sv = f2c::view<f2c::fstring<4>>(sbuf, 2);
    CHK(f2c::len(sv) == 4);
    CHK(sv(2) == "WXYZ");

    // 9. C3 strict-aliasing type-pun (same-TU & cross-function, float <-> int32)
    alignas(8) unsigned char raw_mem[32] = {};
    CHK(c3_type_pun_same_tu(raw_mem) == 3.0f);
    CHK(c3_alias_view_multidim_pun(raw_mem) == 7.5f);

    float fb[4] = {1.0f, 1.0f, 1.0f, 1.0f};
    auto fv = f2c::view<float>(fb, 2, 2);
    int32_t five_bits = 0;
    float five = 5.0f;
    std::memcpy(&five_bits, &five, sizeof(five_bits));
    write_int_bits(fb, 4, five_bits);
    CHK(fv(2, 2) == 5.0f);

    // 10. Complex <-> Real legacy F77 view aliasing
    f2c_c16 zbuf[2] = {{1.0, 2.0}, {3.0, 4.0}};
    auto zv = f2c::view<f2c_c16>(zbuf, 2);
    auto rv_z = f2c::view<f2c_r8>(zbuf, 2, 2);
    rv_z(2, 1) = 9.5;
    CHK(static_cast<f2c_c16>(zv(1)).i == 9.5);
    CHK(f2c::dimag(zv(1)) == 9.5);

    // 11. Unaligned (+1 byte) access via dyn_view & alias_view
    alignas(8) unsigned char unaligned[32] = {};
    auto uv = f2c::view<double>(unaligned + 1, 2);
    uv(1) = 1.25;
    uv(2) = -3.75;
    CHK(uv(1) == 1.25 && uv(2) == -3.75);

    // 12. 3D alias_view subscript disambiguation (regression guard for 4bdd818ac)
    double a3buf[8] = {1, 2, 3, 4, 5, 6, 7, 8};
    auto av3 = f2c::alias_arr<double, 3>(a3buf, {2, 2, 2});
    av3(2, 1, 2) = 99.0;
    CHK(av3(2, 1, 2) == 99.0);
    CHK(av3(int64_t{2}, int64_t{1}, int64_t{2}) == 99.0);

    std::printf("test_dyn_view: [%d checks, %d failures]\n", g_checks, g_fails);
    return g_fails == 0 ? 0 : 1;
}
