#include <cassert>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <type_traits>
#include <vector>

#include "runtime/common.h"
#include "runtime/f2c_call_helpers.h"
#include "runtime/fortran_descriptor.h"
#include "runtime/fortran_string.h"

namespace {

int g_checks = 0;
int g_fails = 0;

void check(bool cond, const char* msg, int line) {
    ++g_checks;
    if (!cond) {
        std::fprintf(stderr, "FAIL line %d: %s\n", line, msg);
        ++g_fails;
    }
}

#define CHECK(cond) check((cond), #cond, __LINE__)

// 1. ABI layout invariants (unchanged across both ABIs)
template <typename T>
void check_abi_layout() {
    using D0 = f2c::fortran_array<T, 0>;
    using D1 = f2c::fortran_array<T, 1>;
    using D2 = f2c::fortran_array<T, 2>;
#ifdef F2C_ABI_IFORT
    static_assert(offsetof(D1, base_addr) == 0);
    static_assert(offsetof(D1, elem_len) == sizeof(void*));
    static_assert(offsetof(D1, _reserved0) == sizeof(void*) + sizeof(size_t));
    static_assert(offsetof(D1, _flags) == sizeof(void*) + sizeof(size_t) + sizeof(ptrdiff_t));
    static_assert(offsetof(D1, _rank) == sizeof(void*) + sizeof(size_t) + 2 * sizeof(ptrdiff_t));
    static_assert(offsetof(D1, _type) == sizeof(void*) + sizeof(size_t) + 3 * sizeof(ptrdiff_t));
    static_assert(offsetof(D1, dim) == 6 * sizeof(void*));
    static_assert(sizeof(typename D1::dim_t) == 3 * sizeof(ptrdiff_t));
    static_assert(sizeof(D0) == sizeof(D1));
    static_assert(sizeof(D2) == sizeof(D1) + sizeof(typename D1::dim_t));
#else
    static_assert(offsetof(D1, data) == 0);
    static_assert(offsetof(D1, offset) == sizeof(void*));
    static_assert(offsetof(D1, dtype) == sizeof(void*) + sizeof(ptrdiff_t));
    static_assert(offsetof(D1, span) == offsetof(D1, dtype) + sizeof(typename D1::dtype_t));
    static_assert(offsetof(D1, dim) == offsetof(D1, span) + sizeof(ptrdiff_t));
    static_assert(sizeof(typename D1::dim_t) == 3 * sizeof(ptrdiff_t));
    static_assert(sizeof(D0) == sizeof(D1));
    static_assert(sizeof(D2) == sizeof(D1) + sizeof(typename D1::dim_t));
#endif
}

void test_unallocated_state() {
    f2c::fortran_array<int, 1> d1{};
    CHECK(!d1.is_allocated());
    CHECK(!d1.is_associated());
    CHECK(d1.is_empty());
    // Native ABI parity on zero-initialized unallocated descriptors:
    // gfortran computes ub - lb + 1 == 1 (matching gap_dg_size_kind),
    // while ifort reads extent == 0.  array_traits::size guards !is_allocated().
#ifdef F2C_ABI_IFORT
    CHECK(d1.size() == 0);
    CHECK(d1.extent(0) == 0);
#else
    CHECK(d1.size() == 1);
    CHECK(d1.extent(0) == 1);
#endif
    using IntDesc1 = f2c::fortran_array<int, 1>;
    CHECK(f2c::array_traits<IntDesc1>::size(d1) == 0);
    CHECK(d1.rank() == 1);
    CHECK(!static_cast<bool>(f2c::allocated(d1)));
    CHECK(!static_cast<bool>(f2c::associated(d1)));
    CHECK(!f2c::desc_present<IntDesc1>(&d1));

    d1.set_lbound(0, -5);
    CHECK(!d1.is_allocated());
    CHECK(d1.is_empty());
#ifdef F2C_ABI_IFORT
    CHECK(d1.size() == 0);
    CHECK(d1.extent(0) == 0);
#else
    CHECK(d1.size() == 1);
    CHECK(d1.extent(0) == 1);
#endif

    // Assigning initializer_list to unallocated rank-1 descriptor allocates safely.
    d1 = {42};
    CHECK(d1.is_allocated());
    CHECK(!d1.is_empty());
    CHECK(d1.size() == 1);
    CHECK(d1.extent(0) == 1);
    CHECK(d1(1) == 42);
    CHECK(d1.deallocate() == 0);
    CHECK(!d1.is_allocated());
    CHECK(d1.deallocate() == 1);

    // Unallocated 2D descriptor
    f2c::fortran_array<double, 2> d2{};
    CHECK(!d2.is_allocated());
    CHECK(d2.is_empty());
#ifdef F2C_ABI_IFORT
    CHECK(d2.size() == 0);
    CHECK(d2.extent(0) == 0);
    CHECK(d2.extent(1) == 0);
#else
    CHECK(d2.size() == 1);
    CHECK(d2.extent(0) == 1);
    CHECK(d2.extent(1) == 1);
#endif
    using DblDesc2 = f2c::fortran_array<double, 2>;
    CHECK(f2c::array_traits<DblDesc2>::size(d2) == 0);
    CHECK(d2.rank() == 2);
}

void test_assumed_size_extent_minus_one() {
    int buf[8] = {1, 2, 3, 4, 5, 6, 7, 8};
    ptrdiff_t ext2[2] = {4, -1};
    ptrdiff_t lb2[2] = {1, 1};
    ptrdiff_t st2[2] = {1, 4};
    auto d2 = f2c::fortran_array<int, 2>::from_strides(buf, ext2, lb2, st2);
    CHECK(d2.is_allocated());
    CHECK(d2.extent(0) == 4);
    CHECK(d2.extent(1) == -1);
    CHECK(f2c::ubound<f2c_i4>(d2, 2) == -1);

    ptrdiff_t ext3[3] = {0, 4, -1};
    ptrdiff_t lb3[3] = {1, 1, 1};
    ptrdiff_t st3[3] = {1, 0, 0};
    auto d3 = f2c::fortran_array<int, 3>::from_strides(buf, ext3, lb3, st3);
    CHECK(d3.extent(0) == 0);
    CHECK(d3.extent(1) == 4);
    CHECK(d3.extent(2) == -1);
    CHECK(d3.size() == 0);
    CHECK(d3.is_empty());
}

void test_allocated_empty_arrays() {
    f2c::fortran_array<int, 1> e1{};
    CHECK(e1.resize(0) == 0);
    CHECK(e1.is_allocated());
    CHECK(e1.is_empty());
    CHECK(e1.size() == 0);
    CHECK(e1.extent(0) == 0);
    CHECK(e1.base() != nullptr);
    CHECK(static_cast<bool>(f2c::allocated(e1)));
    auto a1 = e1.to_arr();
    CHECK(a1.capacity() == 0);
    auto s1 = e1.slice(f2c::range{1, 0, 1});
    CHECK(s1._empty());
    CHECK(s1.size() == 0);
    auto sd1 = s1.to_descriptor();
    CHECK(sd1.is_allocated());
    CHECK(sd1.is_empty());
    CHECK(sd1.size() == 0);
    CHECK(e1.deallocate() == 0);
    CHECK(e1.deallocate() == 1);

    f2c::fortran_array<int, 2> e2{};
    CHECK(e2.resize(3, 0) == 0);
    CHECK(e2.is_allocated());
    CHECK(e2.is_empty());
    CHECK(e2.extent(0) == 3);
    CHECK(e2.extent(1) == 0);
    CHECK(e2.size() == 0);
    CHECK(e2.base() != nullptr);
    auto a2 = e2.to_arr();
    CHECK(a2.capacity() == 0);
    CHECK(e2.deallocate() == 0);

    // Negative extent clamps to zero-size allocated descriptor
    f2c::fortran_array<int, 1> eneg{};
    CHECK(eneg.resize(-2) == 0);
    CHECK(eneg.is_allocated());
    CHECK(eneg.is_empty());
    CHECK(eneg.size() == 0);
    CHECK(eneg.extent(0) == 0);
    CHECK(eneg.deallocate() == 0);

    // from_contiguous with nullptr and 0 extent substitutes sentinel
    ptrdiff_t ext0[1] = {0};
    ptrdiff_t lb1[1] = {1};
    auto fc0 = f2c::fortran_array<int, 1>::from_contiguous(nullptr, ext0, lb1);
    CHECK(fc0.is_allocated());
    CHECK(fc0.is_empty());
    CHECK(fc0.base() != nullptr);
    CHECK(fc0.size() == 0);
}

void test_zero_span_fallback_gfortran() {
#ifndef F2C_ABI_IFORT
    int buf[4] = {10, 20, 30, 40};
    f2c::fortran_array<int, 1> d{};
    d.data = buf;
    d.dtype.elem_len = sizeof(int);
    d.dtype.rank = 1;
    d.dtype.type = 1;
    d.span = 0;
    d.dim[0].stride = 1;
    d.dim[0].lbound = 1;
    d.dim[0].ubound = 4;
    d.offset = -1;

    CHECK(d.is_allocated());
    CHECK(d.elem_len_bytes() == static_cast<ptrdiff_t>(sizeof(int)));
    CHECK(d.elem_storage_size() == sizeof(int));
    CHECK(d.stride_bytes(0) == static_cast<ptrdiff_t>(sizeof(int)));
    CHECK(d.desc_offset() == -1);
    CHECK(d.contiguous());
    CHECK(d(1) == 10 && d(2) == 20 && d(3) == 30 && d(4) == 40);
    d(3) = 300;
    CHECK(buf[2] == 300);
    auto sv = d.slice(f2c::range{2, 4, 1});
    auto av = sv.to_arr();
    CHECK(av.capacity() == 3);
    CHECK(av(1) == 20 && av(2) == 300 && av(3) == 40);
    auto whole = d.to_arr();
    CHECK(whole(1) == 10 && whole(3) == 300 && whole(4) == 40);
#endif
}

void test_zero_width_char() {
    using C1 = f2c::fortran_array<f2c::fstring<0>, 1>;
    ptrdiff_t ext3[1] = {3};
    ptrdiff_t lb1[1] = {1};
    auto c3 = C1::from_contiguous(nullptr, ext3, lb1, size_t{0});
    CHECK(c3.is_allocated());
    CHECK(!c3.is_empty());
    CHECK(c3.size() == 3);
    CHECK(c3.elem_len_bytes() == 0);
    CHECK(c3.stride_bytes(0) == 0);
#ifdef F2C_ABI_IFORT
    CHECK(c3.elem_stride(0) == 0); // must not SIGFPE on ifort
#else
    CHECK(c3.elem_stride(0) == 1); // gfortran stores element-unit stride
#endif
    CHECK(c3.contiguous());
    auto s3 = c3.slice(f2c::range{1, 3, 1});
    CHECK(s3.size() == 3);
    auto sd3 = s3.to_descriptor();
    CHECK(sd3.elem_len_bytes() == 0);
    CHECK(sd3.size() == 3);
    auto a3 = c3.to_arr();
    CHECK(a3.capacity() == 3);
    CHECK(a3(1).len() == 0 && a3(3).len() == 0);
    auto view3 = f2c::as_char_array(c3, 0);
    CHECK(view3.count() == 3);
    CHECK(view3.capacity() == 0);
    CHECK(view3.size() == 0);

    ptrdiff_t ext0[1] = {0};
    auto c0 = C1::from_contiguous(nullptr, ext0, lb1, size_t{0});
    CHECK(c0.is_allocated());
    CHECK(c0.is_empty());
    CHECK(c0.size() == 0);
    CHECK(c0.elem_len_bytes() == 0);
    CHECK(c0.stride_bytes(0) == 0);
#ifdef F2C_ABI_IFORT
    CHECK(c0.elem_stride(0) == 0);
#else
    CHECK(c0.elem_stride(0) == 1);
#endif
    auto s0 = c0.slice(f2c::range{1, 0, 1});
    CHECK(s0._empty());
    CHECK(s0.size() == 0);
    auto a0 = c0.to_arr();
    CHECK(a0.capacity() == 0);

    // Non-contiguous zero-width char on gfortran preserves stride check
#ifndef F2C_ABI_IFORT
    ptrdiff_t st2[1] = {2};
    auto c3_strided = C1::from_strides(static_cast<f2c::fstring<0>*>(nullptr), ext3, lb1, st2, size_t{0});
    CHECK(!c3_strided.contiguous());
#endif
}

void test_negative_strides_and_empty_slices() {
    int buf[6] = {1, 2, 3, 4, 5, 6};
    ptrdiff_t ext6[1] = {6};
    ptrdiff_t lb1[1] = {1};
    ptrdiff_t st_neg1[1] = {-1};
    auto dneg1 = f2c::fortran_array<int, 1>::from_strides(&buf[5], ext6, lb1, st_neg1);
    CHECK(!dneg1.contiguous());
    CHECK(dneg1.stride_bytes(0) == -static_cast<ptrdiff_t>(sizeof(int)));
    CHECK(dneg1(1) == 6 && dneg1(6) == 1);
    CHECK(dneg1.flat_elem(0) == 6 && dneg1.flat_elem(5) == 1);

    // Stepped negative stride: buf[5], buf[3], buf[1] -> 6, 4, 2
    ptrdiff_t ext3[1] = {3};
    ptrdiff_t st_neg2[1] = {-2};
    auto dneg2 = f2c::fortran_array<int, 1>::from_strides(&buf[5], ext3, lb1, st_neg2);
    CHECK(!dneg2.contiguous());
    CHECK(dneg2(1) == 6 && dneg2(2) == 4 && dneg2(3) == 2);
    // fill(initializer_list) must respect negative strides and leave neighbors intact
    dneg2.fill({10, 20, 30});
    CHECK(buf[0] == 1 && buf[1] == 30 && buf[2] == 3 &&
          buf[3] == 20 && buf[4] == 5 && buf[5] == 10);

    // Full slice of strided parent MUST NOT take _contiguous_count fast path
    auto full_sv = dneg2.slice(f2c::range{1, 3, 1});
    CHECK(full_sv._contiguous_count() == 0);
    f2c::arr<int, 1> rhs(3);
    rhs(1) = 100; rhs(2) = 200; rhs(3) = 300;
    full_sv = rhs;
    CHECK(buf[0] == 1 && buf[1] == 300 && buf[2] == 3 &&
          buf[3] == 200 && buf[4] == 5 && buf[5] == 100);

    // Triplet slices on a contiguous descriptor
    int b[6] = {10, 20, 30, 40, 50, 60};
    auto d = f2c::fortran_array<int, 1>::from_contiguous(b, ext6, lb1);
    auto r1 = d.slice(f2c::range{5, 1, -1});
    CHECK(r1.size() == 5);
    CHECK(r1(1) == 50 && r1(5) == 10);
    auto r2 = d.slice(f2c::range{5, 1, -2});
    CHECK(r2.size() == 3);
    CHECK(r2(1) == 50 && r2(2) == 30 && r2(3) == 10);

    // Empty triplets (must have count == 0, never 1)
    CHECK(d.slice(f2c::range{5, 4, 2}).size() == 0);
    CHECK(d.slice(f2c::range{1, 5, -1}).size() == 0);
    CHECK(d.slice(f2c::range{5, 3, 1}).size() == 0);
    CHECK(d.slice(f2c::range{2, 1, 4}).size() == 0);
    // Preserve gap_dg_is_contiguous_1 STOP 6 & STOP 7 semantics
    CHECK(!d.slice(f2c::range{2, 1, 4}).contiguous());
    CHECK(d.slice(f2c::range{2, 1, 1}).contiguous());

    // Empty slice_view::to_arr() and assoc_base() safety
    auto empty_sv = d.slice(f2c::range{5, 4, 2});
    CHECK(empty_sv._empty());
    CHECK(empty_sv.assoc_base() != nullptr);
    auto empty_arr = empty_sv.to_arr();
    CHECK(empty_arr.capacity() == 0);
}

void test_non1_lbounds_remap_and_row_col() {
    // 2D (3x3) with non-1 lower bounds (-2:0, 0:2)
    int raw[9] = {1, 2, 3, 4, 5, 6, 7, 8, 9};
    ptrdiff_t ext2[2] = {3, 3};
    ptrdiff_t lb2[2] = {-2, 0};
    auto d = f2c::fortran_array<int, 2>::from_contiguous(raw, ext2, lb2);
#ifndef F2C_ABI_IFORT
    // offset = -((-2)*1 + 0*3) = 2
    CHECK(d.desc_offset() == 2);
#else
    CHECK(d.desc_offset() == 0);
#endif
    CHECK(d.contiguous());
    CHECK(d(-2, 0) == 1 && d(-1, 1) == 5 && d(0, 2) == 9);
    d(-1, 1) = 55;
    CHECK(raw[4] == 55);

    // Strided 2D view: 2x2 taken from raw with strides {1, 4} -> {raw[0], raw[1], raw[4], raw[5]}
    int mat[8] = {1, 2, 99, 98, 5, 6, 97, 96};
    ptrdiff_t ext2s[2] = {2, 2};
    ptrdiff_t lb2s[2] = {0, 10};
    ptrdiff_t st2s[2] = {1, 4};
    auto ds = f2c::fortran_array<int, 2>::from_strides(mat, ext2s, lb2s, st2s);
    CHECK(!ds.contiguous());
    CHECK(ds(0, 10) == 1 && ds(1, 10) == 2 && ds(0, 11) == 5 && ds(1, 11) == 6);
    // row(0) reads/writes mat[0] and mat[4] (stride 4, NOT extent(0)=2!)
    auto rw = ds.row(0);
    CHECK(rw(1) == 1 && rw(2) == 5);
    rw(2) = 500;
    CHECK(mat[4] == 500 && mat[2] == 99);
    // col(11) reads/writes mat[4] and mat[5]
    auto cl = ds.col(11);
    CHECK(cl(1) == 500 && cl(2) == 6);
    cl(1) = 501;
    CHECK(mat[4] == 501);
    // Partial row/col sections with negative step and empty range
    auto empty_r = ds._row_section(0, 11, 10, 1);
    CHECK(empty_r.size() == 0);
    auto rev_r = ds._row_section(0, 11, 10, -1);
    CHECK(rev_r.size() == 2 && rev_r(1) == 501 && rev_r(2) == 1);

    // remap_bounds
    int lin[6] = {11, 12, 13, 14, 15, 16};
    ptrdiff_t ext6[1] = {6};
    ptrdiff_t lb1[1] = {1};
    auto base1 = f2c::fortran_array<int, 1>::from_contiguous(lin, ext6, lb1);
    f2c::fortran_array<int, 2> remapped{};
    remapped.set_base_runtime(base1.base());
    remapped.remap_bounds({-1, 10}, {0, 12});
    CHECK(remapped.extent(0) == 2 && remapped.extent(1) == 3);
    CHECK(remapped(-1, 10) == 11 && remapped(0, 12) == 16);
}

void test_non_multiple_byte_stride_ifort() {
#ifdef F2C_ABI_IFORT
    // 3 int32 values laid out at byte offsets 0, 10, 20 (stride_bytes=10, elem_len=4)
    alignas(8) unsigned char raw[32] = {};
    const int v0 = 101, v1 = 202, v2 = 303;
    std::memcpy(raw + 0, &v0, sizeof(int));
    std::memcpy(raw + 10, &v1, sizeof(int));
    std::memcpy(raw + 20, &v2, sizeof(int));

    f2c::fortran_array<int, 1> d{};
    d.base_addr = raw;
    d.elem_len = sizeof(int);
    d._flags = 0x40000085;
    d._rank = 1;
    d.dim[0].extent = 3;
    d.dim[0].stride_bytes = 10;
    d.dim[0].lower_bound = 1;

    CHECK(d.is_allocated());
    CHECK(d.stride_bytes(0) == 10);
    CHECK(!d.contiguous());
    CHECK(d(1) == 101 && d(2) == 202 && d(3) == 303);
    CHECK(d.flat_elem(0) == 101 && d.flat_elem(1) == 202 && d.flat_elem(2) == 303);
    d(2) = 222;
    int got = 0;
    std::memcpy(&got, raw + 10, sizeof(int));
    CHECK(got == 222);
    auto av = d.to_arr();
    CHECK(av(1) == 101 && av(2) == 222 && av(3) == 303);
#endif
}

void test_rank_reduction_realloc_and_assoc() {
    // 2D -> 1D rank reduction + bidirectional write-back
    int raw[6] = {1, 2, 3, 4, 5, 6};
    ptrdiff_t ext2[2] = {2, 3};
    ptrdiff_t lb2[2] = {-1, 10};
    auto mat = f2c::fortran_array<int, 2>::from_contiguous(raw, ext2, lb2);
    auto row_sv = mat.slice(f2c::range{0, 0, 1}, f2c::range{10, 12, 1});
    (void)row_sv;
    // Mixed fixed-subscript slice reduces rank 2 -> 1
    auto row1d = mat(0, f2c::all_bound{});
    CHECK(row1d.size() == 3);
    CHECK(row1d(1) == 2 && row1d(2) == 4 && row1d(3) == 6);
    auto row_desc = row1d.to_descriptor();
    CHECK(row_desc.rank() == 1);
    CHECK(!row_desc.contiguous());
    CHECK(row_desc.extent(0) == 3);
    CHECK(row_desc(1) == 2 && row_desc(2) == 4 && row_desc(3) == 6);
    row_desc(2) = 40;
    CHECK(mat(0, 11) == 40 && raw[3] == 40);

    // _realloc_like preserves lower bounds when extents match
    f2c::fortran_array<int, 1> dst{};
    CHECK(dst.resize(3) == 0);
    dst.set_lbound(0, 7);
    f2c::arr<int, 1> src(std::array<int, 1>{3}, std::array<int, 1>{1});
    src(1) = 10; src(2) = 20; src(3) = 30;
    dst = src;
    CHECK(dst.lbound(0) == 7 && dst.extent(0) == 3);
    CHECK(dst(7) == 10 && dst(9) == 30);

    // assign_component takes source bounds even when extents match
    dst.assign_component(src);
    CHECK(dst.lbound(0) == 1 && dst.extent(0) == 3);
    CHECK(dst(1) == 10 && dst(3) == 30);
    CHECK(dst.deallocate() == 0);

    // Bidirectional pointer association via ptr_array_bind_section and bind_to
    f2c::ptr_array<int, 1> pa;
    f2c::ptr_array_bind_section(pa, row1d);
    CHECK(pa.extent(0) == 3);
    CHECK(pa(1) == 2 && pa(2) == 40 && pa(3) == 6);
    pa(3) = 60;
    CHECK(mat(0, 12) == 60 && raw[5] == 60);

    f2c::fortran_array<int, 1> pdesc{};
    pdesc.bind_to(row_desc);
    CHECK(pdesc.is_associated());
    CHECK(static_cast<bool>(f2c::associated(pdesc, row_desc)));
    pdesc(1) = 20;
    CHECK(raw[1] == 20);
}

} // namespace

int main() {
    check_abi_layout<int>();
    check_abi_layout<double>();
    check_abi_layout<f2c::fstring<0>>();

    test_unallocated_state();
    test_assumed_size_extent_minus_one();
    test_allocated_empty_arrays();
    test_zero_span_fallback_gfortran();
    test_zero_width_char();
    test_negative_strides_and_empty_slices();
    test_non1_lbounds_remap_and_row_col();
    test_non_multiple_byte_stride_ifort();
    test_rank_reduction_realloc_and_assoc();

    std::printf("test_fortran_descriptor_protocol (%s): %d checks, %d failures\n",
#ifdef F2C_ABI_IFORT
                "ifort ABI",
#else
                "gfortran ABI",
#endif
                g_checks, g_fails);
    return g_fails == 0 ? 0 : 1;
}
