// ═══════════════════════════════════════════════════════════════
// An implied-DO whose BOUNDS are reference wrappers (tests/runtime/)
//
// A COMMON-block member is stored in the block's shared bytes, so the
// generated C++ binds it through `common_ref<T>` rather than naming a plain
// scalar.  A FORMATTED WRITE's output item is lowered to the runtime's
// `ido(start, end, func)` generator, and F2018 19.5.3.2 makes the control an
// ordinary scalar of the loop variable's type — so `ido` must deduce that
// scalar type by looking THROUGH the wrapper.
//
// `std::common_type_t<S, E>` answers the wrapper itself, so `ido` then tried
// to construct a `common_ref<int>` from a bare integer:
//
//     error: no matching function for call to
//            'f2c::common_ref<int>::common_ref(int)'
//
// NASTRAN-95's mis/cfe1ao.f and mis/cfe2ao.f write
// `WRITE (NOUT,fmt) (V3(I),I=NORDP1,NORD2)` with both bounds in `/FEERXC/`
// and REAL(8) data; every such translation unit failed to compile, and that
// is what this probe pins.
//
// The probe is a C++ file rather than an .f case because the defect lives in
// the runtime's deduction, and its TRIGGER is a combination of wrapper
// arguments, a view container and a mismatched lambda parameter that the
// Fortran front end only reaches through a specific source shape.  Asserting
// it here states the contract directly: `ido` accepts wrapped bounds and
// walks the right range.
// ═══════════════════════════════════════════════════════════════
#include "runtime/common.h"
#include "check.h"

int main() {
    // Two wrapper-typed bounds, as a COMMON block produces.
    int lo_val = 2, hi_val = 5;
    f2c::common_ref<f2c_i4> lo = {};
    f2c::common_ref<f2c_i4> hi = {};
    lo._ptr = &lo_val;
    hi._ptr = &hi_val;

    // A VIEW over external storage — the shape a dummy array has.
    f2c_r8 buf[6] = {0.0, 10.0, 20.0, 30.0, 40.0, 50.0};
    f2c::array<f2c_r8, 1, f2c::ext<1, 1>> v3{buf};

    // The control is INTEGER while the items are REAL(8): that mismatch is
    // part of the shape NASTRAN writes, and it is what makes the deduction
    // take the wrapper path instead of a same-type shortcut.
    auto gen = f2c::ido(lo, hi, [v3](f2c_i4 i) { return v3(i); });

    // The generator's own walk: four elements, 2..5 in ascending order.
    int seen = 0;
    double sum = 0.0;
    gen.for_each([&](double x) {
        sum += x;
        ++seen;
    });
    CHECK_EQ(seen, 4);
    // v3(2..5) selects the four elements 10,20,30,40 of the buffer.
    CHECK(sum > 99.999999 && sum < 100.000001);

    // The same call with a literal step must deduce identically.
    auto gen3 = f2c::ido(lo, hi, f2c_i4{1}, [v3](f2c_i4 i) { return v3(i); });
    int seen3 = 0;
    gen3.for_each([&](double) { ++seen3; });
    CHECK_EQ(seen3, 4);

    return rt_check::done();
}
