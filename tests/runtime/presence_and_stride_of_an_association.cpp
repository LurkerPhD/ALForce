// Two facts a CALLER-built descriptor must state about an association — the
// ELEMENT STEP, and the association STATUS — plus the sentinel that makes a
// null actual PRESENT for a pointer dummy.
//
// 1. Is the association's storage adjacent?  A POINTER may designate a
//    stepped section (`p => a(1:10:3)`, F2018 9.7.1 R927) and Fortran
//    associates it with an assumed-shape dummy DIRECTLY (15.5.2.4), so the
//    descriptor the caller builds carries the actual's stride.  A factory
//    that states 1 by construction told the callee the elements were
//    adjacent: IS_CONTIGUOUS answered TRUE and every element walk read the
//    elements BETWEEN them (the e2e case gap_dg_is_contiguous_4).
//
// 2. Is the pointer ASSOCIATED?  The status is its own fact, not
//    ``data_ != nullptr`` (F2018 16.9.160 p1: a zero-sized target is
//    associated with no element address), and every `p => a(lo:hi)` bind
//    used to leave it false.
//
// 3. Can a null actual be PRESENT?  F2018 15.5.2.12's absence rule is
//    written for a dummy that is neither POINTER nor ALLOCATABLE.  For one
//    that is, a supplied NULL() leaves the dummy PRESENT and merely
//    disassociated — which the front end states by passing the address of a
//    null object, not a null slot (the e2e case gap_dg_optional_absent_1).
#include "runtime/common.h"

#include "check.h"

namespace {

void stride_of_a_whole_array_is_dense() {
    f2c::arr<f2c_i4, 1> a({1, 2, 3, 4});
    f2c::ptr_array<f2c_i4> p;
    p.bind_to(a);
    CHECK(p.elem_stride() == 1);
    CHECK(f2c::elem_stride_of(p) == 1);
    // The descriptor built from it is contiguous and reads its elements.
    auto d = f2c::array<f2c_i4, 1, f2c::abi>::from_view(
        p.data(), {static_cast<ptrdiff_t>(p.extent(0))},
        {static_cast<ptrdiff_t>(1)}, f2c::elem_stride_of(p));
    CHECK(d.contiguous());
    CHECK(d(1) == 1);
    CHECK(d(4) == 4);
}

void stride_of_a_stepped_association_is_its_step() {
    f2c::arr<f2c_i4, 1> a = f2c::ac_values<f2c_i4>(
        std::make_tuple(f2c::ido(1, 10, [](f2c_i4 i) { return i; })));
    f2c::ptr_array<f2c_i4> p;
    // p => a(1:10:3) — three elements, steps of 3.
    f2c::ptr_array_bind_section(p, a({1, 10, 3}));
    CHECK(f2c::associated(p));
    CHECK(p.elem_stride() == 3);

    auto d = f2c::array<f2c_i4, 1, f2c::abi>::from_view(
        p.data(), {static_cast<ptrdiff_t>(p.extent(0))},
        {static_cast<ptrdiff_t>(1)}, f2c::elem_stride_of(p));
    // The association designates a(1), a(4), a(7), a(10) — and IS_CONTIGUOUS
    // is FALSE for it, exactly as the reference compiler answers.
    CHECK(!d.contiguous());
    CHECK(d(1) == 1);
    CHECK(d(2) == 4);
    CHECK(d(3) == 7);
    CHECK(d(4) == 10);
}

void a_strided_polymorphic_association_keeps_its_step() {
    f2c::arr<f2c_i4, 1> a = f2c::ac_values<f2c_i4>(
        std::make_tuple(f2c::ido(1, 10, [](f2c_i4 i) { return i; })));
    f2c::ptr_array<f2c_i4> p;
    f2c::ptr_array_bind_section(p, a({1, 10, 3}));

    f2c::poly_array<1> v = f2c::poly_array_view<1>(
        p, f2c::poly_tag_scalar<f2c_i4, f2c::poly_integer, 4>(),
        {static_cast<ptrdiff_t>(1)});
    CHECK(!v.contiguous());
    // A SELECT TYPE branch's typed view designates the SAME elements the
    // selector does (F2018 11.1.3) — including the step.
    auto tv = v.view<f2c_i4>();
    CHECK(tv(1) == 1);
    CHECK(tv(2) == 4);
    CHECK(tv(3) == 7);
    CHECK(!f2c::is_contiguous(tv));
}

void an_unlimited_polymorphic_element_keeps_the_step() {
    f2c::arr<f2c_i4, 1> a = f2c::ac_values<f2c_i4>(
        std::make_tuple(f2c::ido(1, 10, [](f2c_i4 i) { return i; })));
    f2c::ptr_array<f2c_i4> p;
    f2c::ptr_array_bind_section(p, a({1, 10, 3}));
    f2c::poly_array<1> v = f2c::poly_array_view<1>(
        p, f2c::poly_tag_scalar<f2c_i4, f2c::poly_integer, 4>(),
        {static_cast<ptrdiff_t>(1)});
    // The 3rd designated element is a(7), not a(3).  ``element`` hands back a
    // NON-OWNING ``poly`` over the designated storage, so its data pointer IS
    // the element.
    const f2c::poly e = v.element(3);
    CHECK(*static_cast<const f2c_i4*>(e.data) == 7);
}

void a_null_actual_leaves_a_pointer_dummy_present() {
    // The slot the front end passes for `call pp(null())` when `pp` declares
    // `integer, pointer, optional :: a`: the ADDRESS OF A NULL DESCRIPTOR.
    void* slot = f2c::null_descriptor_slot<f2c::scalar_ptr<f2c_i4>>();
    CHECK(slot != nullptr);          // PRESENT() is true...
    const auto& d = *static_cast<const f2c::scalar_ptr<f2c_i4>*>(slot);
    CHECK(d.data() == nullptr);      // ...and the dummy is disassociated.
}

}  // namespace

int main() {
    stride_of_a_whole_array_is_dense();
    stride_of_a_stepped_association_is_its_step();
    a_strided_polymorphic_association_keeps_its_step();
    an_unlimited_polymorphic_element_keeps_the_step();
    a_null_actual_leaves_a_pointer_dummy_present();
    return rt_check::done();
}
