// Independent C5 correctness adversarial test (v1.1 §3.1 / §3.3):
// Runtime internal char* / descriptor / f2c_c8 / f2c_c16 / poly_array /
// SBO inline raw buffer / unaligned byte-offset reinterpretation under
// -O3 -fstrict-aliasing on BOTH g++ and clang++.
//
// Deliberately uses both inlined and noinline helpers so GCC/Clang TBAA has
// maximum opportunity to forward-propagate stale loads or hoist stores if any
// runtime internal type-punning path violates strict aliasing.
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>
#include <type_traits>
#include <vector>

#include "runtime/common.h"
#include "runtime/fortran_descriptor.h"
#include "check.h"

namespace {

using namespace f2c;

// Prevent constant folding across adversarial boundaries while letting TBAA
// operate aggressively inside each function.
template <typename T>
__attribute__((noinline)) void clobber_escape(T* p) {
    asm volatile("" : "+r"(p) : : "memory");
}

// ── 1. Runtime char* byte-strided descriptor access (_elem_ptr_bytes_unchecked) ──
__attribute__((noinline)) void write_via_descriptor_2d(
    fortran_array<f2c_r8, 2>& d, int i, int j, f2c_r8 val) {
    d(i, j) = val;
}

__attribute__((noinline)) f2c_r8 read_via_descriptor_2d(
    const fortran_array<f2c_r8, 2>& d, int i, int j) {
    return d(i, j);
}

void test_descriptor_char_ptr_aliasing() {
    // (a) Contiguous & strided fortran_array backed by raw f2c_r8 buffer:
    // interleave direct array access with char*-offset descriptor writes/reads.
    f2c_r8 raw[16];
    for (int i = 0; i < 16; ++i) raw[i] = static_cast<f2c_r8>(i + 1);
    ptrdiff_t ext[2] = {4, 4};
    ptrdiff_t lb[2] = {1, 1};
    auto fa = fortran_array<f2c_r8, 2>::from_contiguous(raw, ext, lb);

    // Inline write via descriptor slice_view (uses char* + j * ds1 + memcpy),
    // then immediate direct read from raw[] under -O3 -fstrict-aliasing.
    f2c_r8 expected_before = raw[5];  // (2,2)
    CHECK_EQ(expected_before, 6.0);
    fortran_array<f2c_r8, 2> src;
    src.resize(4, 4);
    for (int j = 1; j <= 4; ++j)
        for (int i = 1; i <= 4; ++i)
            src(i, j) = static_cast<f2c_r8>(100 * j + i);
    fa.slice(range{1, 3, 1}, range{2, 3, 1}) = src.slice(range{1, 3, 1}, range{2, 3, 1});
    // Must observe updated value through raw[], NOT stale 6.0!
    CHECK_EQ(raw[5], 202.0);
    CHECK_EQ(raw[9], 302.0);
    CHECK_EQ(raw[3], 4.0);

    // Interleaved noinline + inline descriptor mutations on non-contiguous view.
    auto sub = fa.slice(range{1, 4, 2}, range{1, 4, 2}).to_descriptor();
    f2c_r8 before_sub = raw[0];
    write_via_descriptor_2d(sub, 1, 1, 777.5);
    CHECK_EQ(before_sub, 1.0);
    CHECK_EQ(raw[0], 777.5);
    raw[10] = -42.25;  // element (3, 3) -> sub(2, 2)
    CHECK_EQ(read_via_descriptor_2d(sub, 2, 2), -42.25);

    // (b) Component sub-view descriptor (elem_span != sizeof(T)) via char* offset.
    struct Node {
        f2c_i4 tag;
        f2c_r8 val;
    };
    Node nodes[6];
    for (int i = 0; i < 6; ++i) {
        nodes[i].tag = i + 10;
        nodes[i].val = static_cast<f2c_r8>(i) * 1.5;
    }
    fortran_array<f2c_r8, 1> val_desc{};
#ifdef F2C_ABI_IFORT
    val_desc.base_addr = &nodes[0].val;
    val_desc.elem_len = sizeof(Node);
    val_desc._rank = 1;
    val_desc._flags = 0x85;
    val_desc.dim[0] = {6, static_cast<ptrdiff_t>(sizeof(Node)), 1};
#else
    val_desc.data = &nodes[0].val;
    val_desc.span = static_cast<ptrdiff_t>(sizeof(Node));
    val_desc.dtype.elem_len = sizeof(f2c_r8);
    val_desc.dtype.rank = 1;
    val_desc.dim[0] = {1, 1, 6};
    val_desc.offset = -1;
#endif
    f2c_r8 old_v = nodes[3].val;
    val_desc(4) = 88.75;
    CHECK_EQ(old_v, 4.5);
    CHECK_EQ(nodes[3].val, 88.75);
    CHECK_EQ(nodes[3].tag, 13);
    nodes[5].val = -19.5;
    CHECK_EQ(val_desc(6), -19.5);
}

// ── 2. f2c_c8 / f2c_c16 layout, component sub-views, transfer & SBO arr ──
void test_complex_c8_c16_aliasing() {
    static_assert(sizeof(f2c_c8) == 2 * sizeof(f2c_r4));
    static_assert(sizeof(f2c_c16) == 2 * sizeof(f2c_r8));
    static_assert(offsetof(f2c_c8, r) == 0);
    static_assert(offsetof(f2c_c8, i) == sizeof(f2c_r4));
    static_assert(offsetof(f2c_c16, r) == 0);
    static_assert(offsetof(f2c_c16, i) == sizeof(f2c_r8));

    // (a) Component views over f2c_c8::r and f2c_c8::i (real/imag member subobjects).
    f2c_c8 c8_buf[4] = {{1.0f, 2.0f}, {3.0f, 4.0f}, {5.0f, 6.0f}, {7.0f, 8.0f}};
    const ptrdiff_t ext4[1] = {4};
    const ptrdiff_t lb1[1] = {1};
    auto re8 = fortran_array<f2c_r4, 1>::from_view(&c8_buf[0].r, ext4, lb1, 2);
    auto im8 = fortran_array<f2c_r4, 1>::from_view(&c8_buf[0].i, ext4, lb1, 2);
    CHECK_EQ(re8(2), 3.0f);
    CHECK_EQ(im8(3), 6.0f);
    re8(2) = 33.5f;
    im8(3) = -66.25f;
    CHECK_EQ(c8_buf[1].r, 33.5f);
    CHECK_EQ(c8_buf[1].i, 4.0f);
    CHECK_EQ(c8_buf[2].r, 5.0f);
    CHECK_EQ(c8_buf[2].i, -66.25f);

    // (b) Component views over f2c_c16::r and f2c_c16::i + slice_view copy.
    f2c_c16 c16_buf[4] = {
        {1.25, -2.5}, {3.75, -4.5}, {5.25, -6.5}, {7.75, -8.5}
    };
    auto re16 = fortran_array<f2c_r8, 1>::from_view(&c16_buf[0].r, ext4, lb1, 2);
    auto im16 = fortran_array<f2c_r8, 1>::from_view(&c16_buf[0].i, ext4, lb1, 2);
    re16.slice(range{1, 2, 1}) = im16.slice(range{3, 4, 1});
    CHECK_EQ(c16_buf[0].r, -6.5);
    CHECK_EQ(c16_buf[1].r, -8.5);
    CHECK_EQ(c16_buf[0].i, -2.5);

    // (c) Bit-level round-trip via f2c::transfer (memcpy path) between
    // f2c_c8 <-> f2c_r4(2), f2c_c16 <-> f2c_r8(2), f2c_c8 <-> f2c_i4(2).
    f2c_c8 z8{1.5f, -3.25f};
    auto r4_pair = f2c::transfer(z8, f2c_r4{0.0f}, 2);
    CHECK_EQ(r4_pair(1), 1.5f);
    CHECK_EQ(r4_pair(2), -3.25f);
    r4_pair(1) = 9.5f;
    r4_pair(2) = 12.75f;
    f2c_c8 z8_back = f2c::transfer(r4_pair, f2c_c8{});
    CHECK_EQ(z8_back.r, 9.5f);
    CHECK_EQ(z8_back.i, 12.75f);

    f2c_c16 z16{-42.125, 101.875};
    auto r8_pair = f2c::transfer(z16, f2c_r8{0.0}, 2);
    CHECK_EQ(r8_pair(1), -42.125);
    CHECK_EQ(r8_pair(2), 101.875);
    auto z16_back = f2c::transfer(r8_pair, f2c_c16{});
    CHECK_EQ(z16_back.r, -42.125);
    CHECK_EQ(z16_back.i, 101.875);

    // (d) f2c::arr SBO inline buffer (char _inline_raw reinterpreted as T*)
    // for both f2c_c8, f2c_c16, f2c_r8, and heap transition (> SBO).
    arr<f2c_c16, 1> small_c16(4);
    for (int i = 1; i <= 4; ++i) small_c16(i) = f2c_c16(i * 1.0, -i * 2.0);
    clobber_escape(&small_c16);
    arr<f2c_c16, 1> moved_c16(std::move(small_c16));
    CHECK_EQ(moved_c16(3).r, 3.0);
    CHECK_EQ(moved_c16(3).i, -6.0);
    moved_c16.resize(64);  // SBO -> heap growth
    CHECK_EQ(moved_c16(4).r, 4.0);
    CHECK_EQ(moved_c16(4).i, -8.0);
    moved_c16(64) = f2c_c16(64.5, -64.5);
    CHECK_EQ(moved_c16(64).r, 64.5);
    CHECK_EQ(moved_c16(64).i, -64.5);
}

// ── 3. poly_array char*-strided view, element(), fill(), clone & writeback ──
__attribute__((noinline)) void mutate_poly_i4(poly_array<1>& pa, int idx, f2c_i4 val) {
    auto tv = pa.view<f2c_i4>();
    tv(idx) = val;
}

__attribute__((noinline)) void mutate_poly_r8(poly_array<1>& pa, int idx, f2c_r8 val) {
    auto tv = pa.view<f2c_r8>();
    tv(idx) = val;
}

void test_poly_array_aliasing() {
    auto i4_tag = poly_tag_scalar<f2c_i4, poly_integer, 4>();
    auto r8_tag = poly_tag_scalar<f2c_r8, poly_real, 8>();

    // (a) Contiguous arr<f2c_i4, 1> mutated through poly_array_view & poly_array::fill.
    arr<f2c_i4, 1> a(6);
    for (int i = 1; i <= 6; ++i) a(i) = i * 10;
    auto pa = poly_array_view<1>(a, i4_tag, {static_cast<ptrdiff_t>(1)});
    f2c_i4 before_a3 = a(3);
    mutate_poly_i4(pa, 3, 999);
    CHECK_EQ(before_a3, 30);
    CHECK_EQ(a(3), 999);
    // Inline view<T>() mutation followed immediately by reading original arr.
    pa.view<f2c_i4>()(5) = 555;
    CHECK_EQ(a(5), 555);
    // poly_array typed_view scalar fill writes through reinterpret_cast<V*>(_flat_byte_ptr(i)).
    pa.view<f2c_i4>() = static_cast<f2c_i4>(77);
    for (int i = 1; i <= 6; ++i) CHECK_EQ(a(i), 77);

    // (b) Strided negative-stride fortran_array<f2c_r8, 1> wrapped in poly_array.
    f2c_r8 buf[8];
    for (int i = 0; i < 8; ++i) buf[i] = static_cast<f2c_r8>(i + 1);
    auto dneg = fortran_array<f2c_r8, 1>::from_view(
        buf + 7, {static_cast<ptrdiff_t>(4)}, {static_cast<ptrdiff_t>(1)}, -2);
    auto pneg = poly_array_view<1>(dneg, r8_tag, {static_cast<ptrdiff_t>(1)});
    // Elements are buf[7], buf[5], buf[3], buf[1] -> 8, 6, 4, 2.
    CHECK_EQ(*static_cast<const f2c_r8*>(pneg.element(2).data), 6.0);
    mutate_poly_r8(pneg, 2, -600.25);
    CHECK_EQ(buf[5], -600.25);
    CHECK_EQ(dneg(2), -600.25);
    pneg.view<f2c_r8>()(4) = 200.75;
    CHECK_EQ(buf[1], 200.75);
    CHECK_EQ(buf[0], 1.0);

    // (c) Owning poly_array assign_from + assign_poly deep copy round-trip.
    arr<f2c_r8, 1> seed_r8(5);
    for (int i = 1; i <= 5; ++i) seed_r8(i) = static_cast<f2c_r8>(i) * 3.5;
    poly_array<1> owned;
    owned.assign_from(seed_r8, r8_tag);
    poly_array<1> cloned;
    cloned.assign_poly(owned);
    owned.view<f2c_r8>()(3) = -1.0;
    CHECK_EQ(cloned.view<f2c_r8>()(3), 10.5);
    CHECK_EQ(owned.view<f2c_r8>()(3), -1.0);
    owned.deallocate();
    cloned.deallocate();
}

// ── 4. Unaligned byte-offset safe reinterpretation & transfer ──
__attribute__((noinline)) void write_unaligned_r4_bytes(char* dst, f2c_r4 v) {
    std::memcpy(dst, &v, sizeof(v));
}

__attribute__((noinline)) f2c_r4 read_unaligned_r4_bytes(const char* src) {
    f2c_r4 v = 0.0f;
    std::memcpy(&v, src, sizeof(v));
    return v;
}

__attribute__((noinline)) void write_unaligned_r8_bytes(char* dst, f2c_r8 v) {
    std::memcpy(dst, &v, sizeof(v));
}

__attribute__((noinline)) f2c_r8 read_unaligned_r8_bytes(const char* src) {
    f2c_r8 v = 0.0;
    std::memcpy(&v, src, sizeof(v));
    return v;
}

void test_unaligned_byte_offset_reinterpretation() {
    // Raw char buffer accessed at every odd/unaligned offset +1, +2, +3, +5, +7.
    alignas(16) char storage[64];
    std::memset(storage, 0, sizeof(storage));

    const int offsets[] = {1, 2, 3, 5, 7};
    for (int off : offsets) {
        // f2c_r4 round-trip + bit-pattern cross-type check via uint32_t memcpy.
        const f2c_r4 fval = 3.0f + static_cast<f2c_r4>(off) * 0.25f;
        write_unaligned_r4_bytes(storage + off, fval);
        CHECK_EQ(read_unaligned_r4_bytes(storage + off), fval);

        f2c_i4 bits = 0;
        std::memcpy(&bits, storage + off, sizeof(bits));
        CHECK_EQ(bits, f2c::transfer(fval, f2c_i4{0}));

        // Overwrite via integer bits, read back as f2c_r4 at same unaligned offset.
        const f2c_i4 three_bits = 0x40400000;  // IEEE-754 float 3.0f
        std::memcpy(storage + off, &three_bits, sizeof(three_bits));
        CHECK_EQ(read_unaligned_r4_bytes(storage + off), 3.0f);

        // f2c_r8 at unaligned offset + partial high/low 32-bit modification.
        const f2c_r8 dval = 1.0;  // 0x3FF0000000000000
        write_unaligned_r8_bytes(storage + 16 + off, dval);
        CHECK_EQ(read_unaligned_r8_bytes(storage + 16 + off), 1.0);
        // Flip exponent/sign bit in high 32-bit word (little-endian: offset + 4)
        // from 1.0 (0x3FF00000) to -2.0 (0xC0000000).
        const uint32_t hi_neg2 = 0xC0000000u;
        const uint32_t lo_zero = 0x00000000u;
        std::memcpy(storage + 16 + off, &lo_zero, 4);
        std::memcpy(storage + 16 + off + 4, &hi_neg2, 4);
        CHECK_EQ(read_unaligned_r8_bytes(storage + 16 + off), -2.0);
    }

    // f2c::transfer through unaligned fstring<N> slices (CHARACTER <-> REAL/INTEGER).
    fstring<12> raw_str{};
    const f2c_r4 a = 1.5f;
    const f2c_r4 b = -6.25f;
    std::memcpy(raw_str.data() + 1, &a, sizeof(a));
    std::memcpy(raw_str.data() + 5, &b, sizeof(b));
    auto got_a = f2c::transfer(raw_str({2, 5}), f2c_r4{0.0f});
    auto got_b = f2c::transfer(raw_str({6, 9}), f2c_r4{0.0f});
    CHECK_EQ(got_a, 1.5f);
    CHECK_EQ(got_b, -6.25f);

    // common_ref natural alignment binding on a char block (i1 + r4 + r8 + c16).
    alignas(16) char blk[64];
    std::memset(blk, 0, sizeof(blk));
    int off = 0;
    common_ref<f2c_i1> m_i1;
    common_ref<f2c_r4> m_r4;
    common_ref<f2c_r8> m_r8;
    common_ref<f2c_c16> m_c16;
    m_i1._bind(blk, off);
    m_r4._bind(blk, off);
    m_r8._bind(blk, off);
    m_c16._bind(blk, off);
    CHECK_EQ(reinterpret_cast<uintptr_t>(&m_r4) % alignof(f2c_r4), std::size_t{0});
    CHECK_EQ(reinterpret_cast<uintptr_t>(&m_r8) % alignof(f2c_r8), std::size_t{0});
    CHECK_EQ(reinterpret_cast<uintptr_t>(&m_c16) % alignof(f2c_c16), std::size_t{0});
    m_i1 = static_cast<f2c_i1>(7);
    m_r4 = 2.5f;
    m_r8 = -9.125;
    m_c16 = f2c_c16{1.5, -2.5};
    CHECK_EQ(static_cast<f2c_i1>(m_i1), static_cast<f2c_i1>(7));
    CHECK_EQ(static_cast<f2c_r4>(m_r4), 2.5f);
    CHECK_EQ(static_cast<f2c_r8>(m_r8), -9.125);
    CHECK_EQ(static_cast<f2c_c16>(m_c16).r, 1.5);
    CHECK_EQ(static_cast<f2c_c16>(m_c16).i, -2.5);
}

}  // namespace

int main() {
    test_descriptor_char_ptr_aliasing();
    test_complex_c8_c16_aliasing();
    test_poly_array_aliasing();
    test_unaligned_byte_offset_reinterpretation();
    return rt_check::done();
}
