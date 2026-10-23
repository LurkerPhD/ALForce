// ═══════════════════════════════════════════════════════════════
// A COMPLEX value times any INTEGER width (tests/runtime/ — exit status is
// the verdict)
//
// Fortran mixes an INTEGER scalar with a COMPLEX one in the same expression
// (``-2 * pi * cmplx(0,1)``, ``z*i``), and the generated C++ writes that
// scalar at the type the DECLARATION chose.  Under ``-i8`` that type is
// ``f2c_i8`` (``int64_t``), which is neither ``int`` nor a floating type.
//
// Before this contract existed, the complex header declared ``operator*`` for
// ``int`` and for the two real widths only.  ``f2c_i8 * f2c_c8`` then matched
// none of them uniquely — each candidate needs exactly one conversion and the
// three are equally ranked — so the expression was AMBIGUOUS and the
// translation unit did not compile.  It compiled on ``-i4``, where the scalar
// IS ``int``, which is what made it a width-dependent build failure rather
// than an obvious one.
//
// The properties pinned here:
//
//   * every width (``i4``/``i8``, both orders) multiplies, divides, adds and
//     subtracts against a COMPLEX without ambiguity, and
//   * the VALUE is the ordinary complex one — a real scalar scales both
//     parts; it is not an element-wise int operation, and division is complex
//     division, not element-wise division.
//
// The fix is a deducing template restricted to integral types, so its
// conversion sequence is the identity and it beats every non-template
// candidate; a REAL*16 scalar must still take the f2c_r8 overload rather than
// truncate through it, which the last check exercises.
// ═══════════════════════════════════════════════════════════════
#include "runtime/common.h"
#include "check.h"
#include <cstdint>

int main() {
    // ── A COMPLEX times an arbitrary signed width, both orders ──
    {
        const f2c_c8 z(f2c_r4{3}, f2c_r4{4});
        const f2c_i8 i8v = 2;
        const f2c_i4 i4v = 2;

        f2c_c8 r1 = i8v * z;          // int64 * complex
        CHECK(r1.r == f2c_r4{6} && r1.i == f2c_r4{8});  // [i8*C] scales both parts

        f2c_c8 r2 = z * i8v;          // complex * int64
        CHECK(r2.r == f2c_r4{6} && r2.i == f2c_r4{8});  // [C*i8] scales both parts

        f2c_c8 r3 = i4v * z;          // the -i4 spelling, unchanged
        CHECK(r3.r == f2c_r4{6} && r3.i == f2c_r4{8});  // [i4*C] scales both parts

        // int literals and unsuffixed ints must keep resolving as before.
        f2c_c8 r4 = 2 * z;
        CHECK(r4.r == f2c_r4{6} && r4.i == f2c_r4{8});  // [int*C] still resolves
    }

    // ── Division: COMPLEX / integer is element-wise by the real scalar, and
    //    INTEGER / COMPLEX is a full complex division (NOT element-wise). ──
    {
        const f2c_c8 z(f2c_r4{4}, f2c_r4{8});
        const f2c_i8 i8v = 2;

        f2c_c8 q1 = z / i8v;
        CHECK(q1.r == f2c_r4{2} && q1.i == f2c_r4{4});  // [C/i8] divides both parts

        // 2 / (4+8i) = 2(4-8i)/(16+64) = (8/80, -16/80)
        f2c_c8 q2 = i8v / z;
        CHECK(q2.r > f2c_r4{0.0999f} && q2.r < f2c_r4{0.1010f}
              && q2.i < f2c_r4{-0.1999f} && q2.i > f2c_r4{-0.2010f});
    }

    // ── Addition and subtraction, both orders ──
    {
        const f2c_c8 z(f2c_r4{1}, f2c_r4{2});
        const f2c_i8 i8v = 5;

        f2c_c8 a1 = i8v + z;
        CHECK(a1.r == f2c_r4{6} && a1.i == f2c_r4{2});  // [i8+C] adds to the real part

        f2c_c8 s1 = i8v - z;
        CHECK(s1.r == f2c_r4{4} && s1.i == f2c_r4{-2});  // [i8-C] subtracts, negating imag
    }

    // ── The same rule for COMPLEX*16 ──
    //    Not a hypothetical: before both sets were widened, an -i8 build with
    //    any COMPLEX*16 arithmetic failed with "ambiguous overload for
    //    'operator*' (operand types are 'f2c_i8' and 'f2c_c16')".  One rule,
    //    both complex types.
    {
        const f2c_c16 z(f2c_r8{3}, f2c_r8{4});
        const f2c_i8 i8v = 2;

        f2c_c16 p1 = i8v * z;
        CHECK(p1.r == f2c_r8{6} && p1.i == f2c_r8{8});

        f2c_c16 p2 = z * i8v;
        CHECK(p2.r == f2c_r8{6} && p2.i == f2c_r8{8});

        f2c_c16 p3 = i8v + z;
        CHECK(p3.r == f2c_r8{5} && p3.i == f2c_r8{4});

        f2c_c16 p4 = z - i8v;
        CHECK(p4.r == f2c_r8{1} && p4.i == f2c_r8{4});

        f2c_c16 p5 = z / i8v;
        CHECK(p5.r > f2c_r8{1.49} && p5.r < f2c_r8{1.51});
    }

    // ── The template must stay INTEGRAL ──
    //    It is restricted with std::is_integral, so a floating scalar can
    //    never take it.  Checked through the real-width overloads that DO
    //    exist (an r8 scalar against a complex), not through r16, which the
    //    header never declared for complex operands — asserting a capability
    //    the runtime does not offer would be a test of my imagination rather
    //    than of the contract.
    {
        const f2c_c8 z(f2c_r4{1}, f2c_r4{1});
        const f2c_r8 frac = 2.5;
        f2c_c8 r = frac * z;
        CHECK(r.r > f2c_r4{2.49f} && r.r < f2c_r4{2.51f});
    }

    return rt_check::done();
}
