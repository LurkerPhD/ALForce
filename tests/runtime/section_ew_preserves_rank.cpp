// Element-wise arithmetic between a multi-dimensional section and an owning
// array must preserve the shared rank and extents instead of flattening the
// section to rank-1 and discarding the RHS shape (PRIMA cobylb:
// ``conmat(m_lcon+1:m, 1:n) - spread(conmat(m_lcon+1:m, n+1), dim=2, ncopies=n)``
// produced shape (2, 1) instead of (1, 2)).
#include "runtime/common.h"
#include "runtime/array_v2.h"
#include "runtime/array_intrinsics_v2.h"

#include "check.h"

int main() {
    f2c::arr<f2c_r8, 2> conmat(1, 3);
    conmat(1, 1) = -8.0;
    conmat(1, 2) = -8.0;
    conmat(1, 3) = -5.79822;

    auto lhs = conmat({1, 1}, {1, 2});
    auto rhs = f2c::spread(conmat({1, 1}, 3).to_arr(), 2, 2);
    auto diff = f2c::value_of(lhs - rhs);

    CHECK(diff.extent(0) == 1);
    CHECK(diff.extent(1) == 2);
    CHECK(std::abs(diff(1, 1) - (-2.20178)) < 1e-12);
    CHECK(std::abs(diff(1, 2) - (-2.20178)) < 1e-12);

    // Mixed element types (int section + double array) must also keep rank 2.
    f2c::arr<f2c_i4, 2> imat(1, 3);
    imat(1, 1) = 1;
    imat(1, 2) = 2;
    imat(1, 3) = 3;
    auto msum = f2c::value_of(imat({1, 1}, {1, 2}) + rhs);
    CHECK(msum.extent(0) == 1);
    CHECK(msum.extent(1) == 2);
    return 0;
}
