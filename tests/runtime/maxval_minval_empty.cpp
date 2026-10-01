// MAXVAL/MINVAL of a ZERO-LENGTH array must return ±huge, not dereference
// nullptr.
//
// Corpus fact (edd gate TEST 5, group `se2` SIGABRT and group `svd` SIGSEGV):
//
//   build_lapack/curr/src_overlay/SRC/sbdsvdx.cpp:326
//   (source sbdsvdx.f:606)
//
//       EMIN = ABS( MAXVAL( S( ISBEG:ISBEG+NSL-1 ) ) )
//
//   NSL may legitimately be 0 (SSTEVX returns NSL=0 when the interval holds
//   no eigenvalue), which makes S(2:1) a VALID EMPTY SECTION.  Fortran
//   semantics: MAXVAL of a zero-length array is -HUGE() (F2018 16.9.122;
//   MINVAL is +HUGE, 16.9.124).  The runtime used to start with
//
//       T m = a.data()[0]; for (int i = 1; ...) ...
//
//   and with capacity()==0 data() is nullptr, so [0] dereferences null.
//   Measured before the fix: "empty slice: capacity=0 data=(nil) -> SIGSEGV
//   (EXIT=139)".
#include "runtime/common.h"

#include <limits>

#include "check.h"

int main() {
    // Premise: S(2:1) really does build a zero-length view.  Asserted rather
    // than assumed — if this ever stopped holding, the checks below would
    // pass for the wrong reason.
    f2c::arr<f2c_r4> empty(0);
    CHECK_EQ(empty.capacity(), 0);
    CHECK(empty.data() == nullptr);

    // The regression: these dereferenced null before the fix.
    constexpr f2c_r4 huge = std::numeric_limits<f2c_r4>::max();
    CHECK_EQ(f2c::maxval(empty), -huge);
    CHECK_EQ(f2c::minval(empty), huge);

    // Reverse red line: the ordinary path is unchanged.  A fix that made
    // every maxval return -huge would satisfy the checks above.
    f2c::arr<f2c_r4> a(3);
    a(1) = 2.0f;
    a(2) = -1.0f;
    a(3) = 5.0f;
    CHECK_EQ(f2c::maxval(a), 5.0f);
    CHECK_EQ(f2c::minval(a), -1.0f);

    return rt_check::done();
}
