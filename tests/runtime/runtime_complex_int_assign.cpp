// The runtime's complex/logical operators must not be AMBIGUOUS, and must
// mean what Fortran means.
//
// Two shapes the generated code needs, both of which g++ rejects today:
//
// 1. Assigning an INTEGER to a complex.  ``f2c_c16`` declares exactly two
//    assignment operators — ``operator=(f2c_r8)`` and ``operator=(int)`` — so
//    an integer of any other width needs a conversion for BOTH and the two
//    are equally ranked:
//
//        zblat3_64.cpp:5281: error: ambiguous overload for 'operator='
//          (operand types are 'f2c_c16' and 'f2c_i8' {aka 'long int'})
//
//    ``f2c_c8`` is worse: its three overloads (``f2c_r4``, ``f2c_r8``,
//    ``int``) are ALL conversions from an integer, so it is ambiguous for
//    every integer width including ``int`` itself.
//
// 2. ``||`` / ``&&`` between two different logical widths.  ``f2c_l8``
//    provides ``operator||(f2c_l8, f2c_l8)`` and ``operator||(f2c_l8, bool)``,
//    so ``f2c_l8 || f2c_l4`` needs one conversion either way
//    (``f2c_l4→f2c_l8`` or ``f2c_l4→bool``) and is ambiguous:
//
//        zblat3_64.cpp:1300: error: ambiguous overload for 'operator||'
//          (operand types are 'f2c_l8' and 'f2c_l4')
//
//    Only the ILP64 (``_64``) variants hit this, which is where ``f2c_l8``
//    and ``f2c_l4`` meet in one expression.
//
// These are RUNTIME behaviours, not parser ones, so the probe compiles against
// the shipped headers and CHECKS THE VALUES: an overload added with the wrong
// conversion (e.g. ``operator=(long)`` that truncates to int, or one that sets
// the imaginary part) would compile and be WRONG, which is the failure mode
// that matters for a numeric runtime.
#include "runtime/common.h"

#include "check.h"

int main() {
    // 1. Integer -> complex assignment, at every integer width.  Checked
    //    after EACH assignment — checking only the last would pass for an
    //    overload that silently dropped the others.
    f2c_c16 z16 = f2c_c16(0.0, 0.0);
    f2c_c8 z8 = f2c_c8(0.0f, 0.0f);
    long i8 = 7;
    int i4 = 7;

    z16 = i8;
    CHECK(z16.r == 7.0 && z16.i == 0.0);   // f2c_i8 (ILP64)
    z16 = i4;
    CHECK(z16.r == 7.0 && z16.i == 0.0);
    z16 = 0;
    CHECK(z16.r == 0.0 && z16.i == 0.0);   // zblat3_64.cpp:5306
    z16 = 9;
    CHECK(z16.r == 9.0 && z16.i == 0.0);
    z8 = i8;
    CHECK(z8.r == 7.0f && z8.i == 0.0f);
    z8 = i4;
    CHECK(z8.r == 7.0f && z8.i == 0.0f);
    z8 = 0;
    CHECK(z8.r == 0.0f && z8.i == 0.0f);
    z8 = 9;
    CHECK(z8.r == 9.0f && z8.i == 0.0f);

    // 2. Mixed-width logical OR/AND.  F||F is FALSE, so it is asserted
    //    negated — `ok &&= F||F` would go false for the right reason and the
    //    probe would fail against a correct runtime.
    f2c_l8 a8 = f2c_l8(1);   // .TRUE.
    f2c_l4 a4 = f2c_l4(1);   // .TRUE.
    f2c_l4 f4 = f2c_l4(0);   // .FALSE.
    f2c_l8 f8 = f2c_l8(0);   // .FALSE.
    CHECK(!bool(f8 || f4));  // F || F -> F
    CHECK(bool(a8 || f4));   // T || F -> T
    CHECK(bool(f8 || a4));   // F || T -> T
    CHECK(bool(a8 || a4));   // T || T -> T
    CHECK(bool(f4 || a8));   // both orders
    CHECK(bool(a4 || f8));
    CHECK(!bool(f8 && f4));  // F && F -> F
    CHECK(bool(a8 && a4));   // T && T -> T

    return rt_check::done();
}
