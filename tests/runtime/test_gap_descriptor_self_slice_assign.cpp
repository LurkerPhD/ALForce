// Runtime probe for aliased non-owning slice_view and overlapping descriptor
// assignments in f2c::fortran_array.
//
// slice_view::to_arr() returns a non-owning view when contiguous. Assigning a
// self-slice that triggers reallocation (x = x(1:3), x = x(2:4), or
// assign_component) freed the backing buffer before reading from the view
// (ASan heap-use-after-free, observed in bspline-fortran sort_unique).
// Overlapping same-shape descriptor assignments (p => x(2:4); p = x(1:3) and
// p = q) also corrupt elements when copying forward in place.
#include <cstddef>
#include <vector>

#include "runtime/common.h"
#include "runtime/fortran_descriptor.h"
#include "check.h"

namespace {

void fill_seq(f2c::fortran_array<double, 1>& a, int n) {
    for (int i = 1; i <= n; ++i) a(i) = static_cast<double>(i * 10);
}

void test_realloc_self_slice_prefix() {
    f2c::fortran_array<double, 1> x;
    x.resize(6);
    fill_seq(x, 6);
    x = x({1, 3});
    CHECK_EQ(x.extent(0), 3);
    CHECK_EQ(x.lbound(0), 1);
    CHECK_EQ(x(1), 10.0);
    CHECK_EQ(x(2), 20.0);
    CHECK_EQ(x(3), 30.0);
}

void test_realloc_self_slice_offset() {
    f2c::fortran_array<double, 1> x;
    x.resize(6);
    fill_seq(x, 6);
    x = x({2, 4});
    CHECK_EQ(x.extent(0), 3);
    CHECK_EQ(x.lbound(0), 1);
    CHECK_EQ(x(1), 20.0);
    CHECK_EQ(x(2), 30.0);
    CHECK_EQ(x(3), 40.0);
}

void test_overlapping_view_forward_copy() {
    std::vector<double> buf = {10.0, 20.0, 30.0, 40.0, 50.0};
    const std::ptrdiff_t ext_all[1] = {5};
    const std::ptrdiff_t ext_sub[1] = {3};
    const std::ptrdiff_t lb1[1] = {1};
    auto whole = f2c::fortran_array<double, 1>::from_view(buf.data(), ext_all, lb1, 1);
    auto p = f2c::fortran_array<double, 1>::from_view(buf.data() + 1, ext_sub, lb1, 1);
    p = whole({1, 3});
    CHECK_EQ(buf[0], 10.0);
    CHECK_EQ(buf[1], 10.0);
    CHECK_EQ(buf[2], 20.0);
    CHECK_EQ(buf[3], 30.0);
    CHECK_EQ(buf[4], 50.0);
}

void test_overlapping_descriptor_copy() {
    std::vector<double> buf = {10.0, 20.0, 30.0, 40.0, 50.0};
    const std::ptrdiff_t ext_sub[1] = {3};
    const std::ptrdiff_t lb1[1] = {1};
    auto p = f2c::fortran_array<double, 1>::from_view(buf.data() + 1, ext_sub, lb1, 1);
    auto q = f2c::fortran_array<double, 1>::from_view(buf.data(), ext_sub, lb1, 1);
    p = q;
    CHECK_EQ(buf[0], 10.0);
    CHECK_EQ(buf[1], 10.0);
    CHECK_EQ(buf[2], 20.0);
    CHECK_EQ(buf[3], 30.0);
    CHECK_EQ(buf[4], 50.0);
}

void test_assign_component_self_slice() {
    f2c::fortran_array<double, 1> x;
    x.resize(6);
    fill_seq(x, 6);
    x.assign_component(x({1, 3}));
    CHECK_EQ(x.extent(0), 3);
    CHECK_EQ(x.lbound(0), 1);
    CHECK_EQ(x(1), 10.0);
    CHECK_EQ(x(2), 20.0);
    CHECK_EQ(x(3), 30.0);

    x.resize(6);
    fill_seq(x, 6);
    x.assign_component(x({2, 4}));
    CHECK_EQ(x.extent(0), 3);
    CHECK_EQ(x.lbound(0), 1);
    CHECK_EQ(x(1), 20.0);
    CHECK_EQ(x(2), 30.0);
    CHECK_EQ(x(3), 40.0);
}

}  // namespace

int main() {
    test_realloc_self_slice_prefix();
    test_realloc_self_slice_offset();
    test_overlapping_view_forward_copy();
    test_overlapping_descriptor_copy();
    test_assign_component_self_slice();
    return rt_check::done();
}
