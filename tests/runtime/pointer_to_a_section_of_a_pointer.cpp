// `tp => tt(lo:hi:st)` where `tt` is ITSELF a POINTER array — the
// association the section accessor cannot express.
//
// The object of a pointer assignment is the section as a DESIGNATOR
// (F2018 9.7.1 R927), so no temporary is involved and the pointer names the
// section's first element, walking with the segment's step composed with the
// target's own association stride.  `tt({lo, hi, st})` is the other reading —
// the section as a VALUE, which 15.5.5.2 associates through a temporary.
// Taking that reading here GATHERED the elements into a fresh owning array
// and then refused the bind ("pointer assignment to a materialized array
// value"), which is why `gap_dg_is_contiguous_4`'s `tp => tt(4::3)` died.
//
// The e2e case only READS `is_contiguous`, and a dense copy answers that
// inquiry at all — so this probe WRITES through the association and reads the
// target back.  A copy passes every read-only check while pinning nothing
// (tests/AGENTS.md: "a read-only case cannot test an association").  The
// assertions below were measured FAILING against the old mechanism: it threw
// at the bind and left `size() == 0`.
#include "runtime/common.h"

#include "check.h"

namespace {

// `tt` owns 10 elements; `tp => tt(4:10:3)` names the 4th, 7th and 10th.
void a_stepped_section_is_an_association_and_keeps_its_step() {
    f2c::ptr_array<f2c_i4> tt;
    tt.resize(10);
    for (int i = 0; i < 10; ++i) tt.flat_elem(i) = (i + 1) * 10;  // 10..100

    f2c::ptr_array<f2c_i4> tp;
    f2c::ptr_array_bind_ptr_section(tp, tt, 4, f2c::sec_elided, 3);

    CHECK_EQ(tp.size(), std::size_t{3});
    CHECK(f2c::associated(tp));
    // The step is the SECTION's, so the elements are not adjacent.
    CHECK_EQ(tp.elem_stride(), 3);
    CHECK(!tp.contiguous());
    // ...and they are tt's 4th, 7th and 10th.
    CHECK_EQ(tp(1), 40);
    CHECK_EQ(tp(2), 70);
    CHECK_EQ(tp(3), 100);
    // A write through the association reaches the target — the fact that
    // separates an association from a copy.  tt(7) is the middle element.
    tp(2) = -7;
    CHECK_EQ(tt.flat_elem(6), -7);
    // The elements BETWEEN the section's are untouched by that write.
    CHECK_EQ(tt.flat_elem(5), 60);
    CHECK_EQ(tt.flat_elem(7), 80);
}

// A CONTIGUOUS section of a pointer is still an association: `tp => tt(4:6)`
// has three adjacent elements, and a write must reach them.
void a_contiguous_section_is_an_association_too() {
    f2c::ptr_array<f2c_i4> tt;
    tt.resize(10);
    for (int i = 0; i < 10; ++i) tt.flat_elem(i) = i + 1;  // 1..10

    f2c::ptr_array<f2c_i4> tp;
    f2c::ptr_array_bind_ptr_section(tp, tt, 4, 6, 1);

    CHECK_EQ(tp.size(), std::size_t{3});
    CHECK(f2c::associated(tp));
    CHECK(tp.contiguous());          // adjacent elements...
    CHECK_EQ(tp(1), 4);
    CHECK_EQ(tp(3), 6);
    tp(1) = 99;                      // ...that belong to tt.
    CHECK_EQ(tt.flat_elem(3), 99);
}

// The step COMPOSES with the target's own association stride.  A section's
// bounds are written in the TARGET's own elements, and each of those is
// already `elem_stride` storage elements apart — so `tp => ts(2:4:2)` over
// `ts => a(1:9:2)` names ts's 2nd and 4th elements, i.e. a(3) and a(7), and
// the association's step in storage is 2*2.  Composing in the wrong unit
// would land on a(5) (the gap between two of ts's elements) instead.
void the_section_step_composes_with_the_targets_own() {
    f2c::arr<f2c_i4, 1> a = f2c::ac_values<f2c_i4>(
        std::make_tuple(f2c::ido(1, 10, [](f2c_i4 i) { return i; })));
    f2c::ptr_array<f2c_i4> ts;
    f2c::ptr_array_bind_section(ts, a({1, 9, 2}));  // a(1),a(3),...,a(9)
    CHECK_EQ(ts.elem_stride(), 2);

    // ts's own elements 2..4 step 2: ts(2)=a(3), ts(4)=a(7).
    f2c::ptr_array<f2c_i4> tp;
    f2c::ptr_array_bind_ptr_section(tp, ts, 2, 4, 2);
    CHECK_EQ(tp.size(), std::size_t{2});
    CHECK_EQ(tp.elem_stride(), 4);   // 2 (section) * 2 (association)
    CHECK_EQ(tp(1), 3);              // a(3)
    CHECK_EQ(tp(2), 7);              // a(7)
    tp(2) = -7;
    CHECK_EQ(a(7), -7);
}

// An ELIDED upper bound is the TARGET's own span (9.5.3.3), exactly as the
// section accessor resolves it — `tp => tt(4:)` on a 10-element tt is 4..10.
void an_elided_bound_is_the_targets_own_span() {
    f2c::ptr_array<f2c_i4> tt;
    tt.resize(10);
    for (int i = 0; i < 10; ++i) tt.flat_elem(i) = i + 1;

    f2c::ptr_array<f2c_i4> tp;
    f2c::ptr_array_bind_ptr_section(tp, tt, 4, f2c::sec_elided, 1);
    CHECK_EQ(tp.size(), std::size_t{7});
    CHECK_EQ(tp(1), 4);
    CHECK_EQ(tp(7), 10);
    tp(7) = -10;
    CHECK_EQ(tt.flat_elem(9), -10);
}

// A section denoting ZERO elements is still an ASSOCIATION (F2018 16.9.160
// p1): the status is its own fact, so `tp => tt(1:0)` is associated with
// nothing designated rather than disassociated.
void a_zero_sized_section_is_still_associated() {
    f2c::ptr_array<f2c_i4> tt;
    tt.resize(10);
    f2c::ptr_array<f2c_i4> tp;
    f2c::ptr_array_bind_ptr_section(tp, tt, 1, 0, 1);
    CHECK_EQ(tp.size(), std::size_t{0});
    CHECK(f2c::associated(tp));      // associated...
    CHECK(tp.data() == nullptr);     // ...with no element address.
}

}  // namespace

int main() {
    a_stepped_section_is_an_association_and_keeps_its_step();
    a_contiguous_section_is_an_association_too();
    the_section_step_composes_with_the_targets_own();
    an_elided_bound_is_the_targets_own_span();
    a_zero_sized_section_is_still_associated();
    return rt_check::done();
}
