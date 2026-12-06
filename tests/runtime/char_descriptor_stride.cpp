// A native caller may pass a noncontiguous CHARACTER section. The view must
// follow descriptor strides for reads and writes rather than copying elements.
#ifndef F2C_COMPILER_GFORTRAN
#define F2C_COMPILER_GFORTRAN
#endif
#ifndef F2C_ABI_GFORTRAN
#define F2C_ABI_GFORTRAN
#endif
#include "runtime/common.h"
#include "check.h"

int main() {
    char data[] = "12345678Qrst";
    f2c::fortran_array<f2c::fstring<0>, 1> descriptor{};
    descriptor.data = data;
    descriptor.span = 4;
    descriptor.dtype.elem_len = 4;
    descriptor.dim[0] = {2, 1, 2};
    auto view = f2c::as_char_array(descriptor, 4);
    CHECK_EQ(view(1)(1), '1');
    CHECK_EQ(view(2)(1), 'Q');
    CHECK_EQ(view.flat_elem(1)(1), 'Q');
    CHECK_EQ(view({1, 2}).flat_elem(1)(1), 'Q');
    view(2)(1) = 'X';
    CHECK_EQ(data[8], 'X');
    CHECK_EQ(data[4], '5');
    descriptor.data = data + 8;
    descriptor.dim[0] = {-2, 1, 2};
    auto reversed = f2c::as_char_array(descriptor, 4);
    CHECK_EQ(reversed(1)(1), 'X');
    CHECK_EQ(reversed(2)(1), '1');

    f2c::fortran_array<f2c::fstring<0>, 2> matrix{};
    matrix.data = data;
    matrix.span = 4;
    matrix.dtype.elem_len = 4;
    matrix.dim[0] = {2, 1, 2};
    matrix.dim[1] = {1, 1, 2};
    auto grid = f2c::as_char_array(matrix, 4);
    CHECK_EQ(grid(2, 1)(1), 'X');
    CHECK_EQ(grid(1, 2)(1), '5');
    CHECK_EQ(grid.flat_elem(1)(1), 'X');
    CHECK_EQ(grid.flat_elem(2)(1), '5');
    f2c::fortran_array<f2c::fstring<0>, 1> allocated{};
    auto owner = f2c::as_alloc_char_array(allocated, 4);
    owner.resize(2);
    owner(1) = "A";
    owner(2) = "B";
    CHECK_EQ(owner(1)(1), 'A');
    CHECK_EQ(owner(2)(1), 'B');
    owner.deallocate();
    return rt_check::done();
}
