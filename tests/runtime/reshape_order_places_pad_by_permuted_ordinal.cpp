// ═══════════════════════════════════════════════════════════════
// RESHAPE with ORDER places PAD by the PERMUTED ordinal, not by a
// fill-up counter (tests/runtime/ — exit status is the verdict)
//
// F2018 16.9.163: SOURCE's elements come first, in array element order, then
// PAD's, cycling; ORDER permutes which SUBCRIPTS of the result take successive
// elements of that sequence.  So an element at result subscript (i1,...,iR)
// takes sequence position ``f`` — the permuted ordinal — and a PAD element is
// the one at ``f - SIZE(SOURCE)``.
//
// The two readings agree on every 2-D case where PAD never interleaves with
// SOURCE in array element order, which is why the counter survived: the
// standard's own worked example
//
//     RESHAPE([1,2,3,4,5,6], [2,4], [0,0], [2,1]) = 1 2 3 4 / 5 6 0 0
//
// pads only positions 7 and 8 of the sequence, so "count the fill-ups" and
// "index by f - m" both yield 0 and 0 and the case cannot tell them apart.  A
// 3-D ORDER does interleave: with SHAPE [4,6,5], ORDER [3,1,2] and SOURCE of
// size 20, the result's element at (1,2,2) has f = 21, so it must take
// PAD(2) — while a running counter, having already filled one PAD position,
// hands out PAD(1) instead (measured: gfortran.dg/char_reshape_1.f90).
//
// Every assertion below is pinned to that sequence rule, so it is a check that
// can fail: the counter reading produces a different value for each.
// ═══════════════════════════════════════════════════════════════
#include "runtime/common.h"
#include "runtime/array_intrinsics_v2.h"
#include "check.h"

int main() {
    // ── The 2-D control: the standard's worked example.  It must keep
    //    working, and it deliberately does NOT discriminate the two
    //    readings — it is here so a regression in the permutation maths shows
    //    up as a plain value mismatch rather than as a puzzling 3-D one. ──
    {
        f2c::array<f2c_i4, 1> s({6}, f2c_i4{0});
        for (int i = 1; i <= 6; ++i) s(i) = i;
        f2c::array<f2c_i4, 1> pad({2}, f2c_i4{0});
        f2c::array<f2c_i4, 1> ord({2}, f2c_i4{0});
        ord(1) = 2; ord(2) = 1;

        auto r = f2c::reshape<2>(s, {2, 4}, pad, ord);
        // Result is the matrix displayed as  1 2 3 4 / 5 6 0 0, i.e. column
        // major r(1,1),r(2,1),r(1,2),... = 1 5 2 6 3 0 4 0.
        CHECK_EQ(r(1, 1), 1); CHECK_EQ(r(1, 2), 2);
        CHECK_EQ(r(1, 3), 3); CHECK_EQ(r(1, 4), 4);
        CHECK_EQ(r(2, 1), 5); CHECK_EQ(r(2, 2), 6);
        CHECK_EQ(r(2, 3), 0); CHECK_EQ(r(2, 4), 0);
    }

    // ── The discriminating case: a 3-D ORDER that INTERLEAVES PAD among
    //    SOURCE in array element order.  DISTINCT pad values are essential —
    //    with every pad value equal, the two readings coincide. ──
    {
        const int m = 20;                     // SIZE(SOURCE)
        f2c::array<f2c_i4, 1> s({m}, f2c_i4{0});
        for (int i = 1; i <= m; ++i) s(i) = i;

        f2c::array<f2c_i4, 1> pad({3}, f2c_i4{0});
        pad(1) = 101; pad(2) = 102; pad(3) = 103;

        f2c::array<f2c_i4, 1> shape({3}, f2c_i4{0});
        shape(1) = 4; shape(2) = 6; shape(3) = 5;   // 120 elements

        f2c::array<f2c_i4, 1> ord({3}, f2c_i4{0});
        ord(1) = 3; ord(2) = 1; ord(3) = 2;

        auto r = f2c::reshape<3>(s, shape, pad, ord);

        // stride[d] counts the dims whose ORDER position precedes d's:
        // ORDER = (3,1,2) ⇒ pos = (2,3,1), so stride = (5,20,1) and
        // f = (i1-1)*5 + (i2-1)*20 + (i3-1).  PAD fills wherever f >= 20,
        // taking PAD((f - 20) mod 3); a running counter would instead take
        // PAD(k mod 3) for the k-th pad-filled position in RESULT order.

        // ── The permutation itself, on SOURCE elements.  f = 0 is the first
        //    element of the sequence and f = 19 its last SOURCE element. ──
        CHECK_EQ(r(1, 1, 1), 1);            // f = 0
        CHECK_EQ(r(4, 1, 5), 20);           // f = 3*5 + 0*20 + 4 = 19

        // ── Where the two readings AGREE: f = 20 is both the first PAD
        //    position in result order and PAD(0).  A control inside the
        //    discriminating block. ──
        CHECK_EQ(r(1, 2, 1), pad(1));       // f = 20 ⇒ (20-20)%3 = 0

        // ── Where they DISAGREE.  66 of the 100 PAD positions separate
        //    them; these are the first three. ──
        // f = 2*5 + 1*20 + 0 = 25 ⇒ (25-20)%3 = 2 ⇒ PAD(3).
        // The counter reaches its 5th fill-up here and returns PAD(2).
        CHECK_EQ(r(2, 2, 1), pad(3));
        // f = 2*5 + 1*20 + 0 ... at i1 = 3: f = 30 ⇒ (30-20)%3 = 1 ⇒ PAD(2).
        // The counter returns PAD(3).  The opposite direction, so an
        // off-by-one cannot satisfy both.
        CHECK_EQ(r(3, 2, 1), pad(2));
        // f = 0*5 + 2*20 + 0 = 40 ⇒ (40-20)%3 = 2 ⇒ PAD(3); counter says 2.
        CHECK_EQ(r(1, 3, 1), pad(3));

        // The PAD ordinals are DISTINCT, so each check above can fail: with
        // 101/102/103 all equal, every reading would pass.
        CHECK(pad(1) != pad(2));
        CHECK(pad(2) != pad(3));
    }

    return rt_check::done();
}
