// Unified pointer-protocol parity probe across ptr_array<T, Rank>,
// fortran_array<T, Rank>, scalar_ptr<T>, and poly_array<N, T>:
//   1. nullify() & is_associated() across all pointer containers (including
//      rank-erased fortran_array<T, 0> preserving its runtime rank, and
//      poly_array<N, T> disassociating without freeing target storage).
//   2. Unified c_f_pointer(cptr, fptr[, shape]) on both ptr_array and
//      fortran_array (initializer_list, arr/fortran_array shape with non-1
//      lower bounds, omitted shape, and nullptr disassociation).
//   3. target_object(desc) parity with c_loc(desc) on fortran_array<T, Rank>.
//   4. bind_to(T*, T*), bind_to(fstrs_view), and bind_to(elem_substr_view) on
//      fortran_array<T, Rank> matching ptr_array<T, Rank>.
//   5. Cross-container associated(p, target) parity (fortran_array <-> ptr_array
//      <-> arr), including disassociated pointer targets and zero-sized targets
//      (F2018 16.9.16).

#include "runtime/common.h"
#include "check.h"

#include <cstddef>
#include <cstring>

using namespace f2c;

int main() {
    // ── 1. nullify() & is_associated() parity across pointer containers ──
    {
        double storage[6] = {1.0, 2.0, 3.0, 4.0, 5.0, 6.0};
        ptrdiff_t ext1[1] = {6};
        ptrdiff_t lb1[1] = {1};
        fortran_array<double, 1> fa1 = fortran_array<double, 1>::from_contiguous(storage, ext1, lb1);
        CHECK(fa1.is_associated());
        CHECK(associated(fa1));
        fa1.nullify();
        CHECK(!fa1.is_associated());
        CHECK(!associated(fa1));
        CHECK(fa1.base() == nullptr);
        // Non-owning nullify must not disturb external storage.
        CHECK_EQ(storage[0], 1.0);
        CHECK_EQ(storage[5], 6.0);

        // Rank-erased descriptor view preserves runtime rank across nullify().
        ptrdiff_t ext2[2] = {2, 3};
        ptrdiff_t lb2[2] = {1, 1};
        fortran_array<double, 2> fa2_backing = fortran_array<double, 2>::from_contiguous(storage, ext2, lb2);
        auto& fa0 = *reinterpret_cast<fortran_array<double, 0>*>(&fa2_backing);
        CHECK(fa0.is_associated());
        CHECK_EQ(fa0.rank(), 2);
        fa0.nullify();
        CHECK(!fa0.is_associated());
        CHECK_EQ(fa0.rank(), 2);

        // ptr_array & scalar_ptr expose uniform is_associated().
        ptr_array<double, 1> pa1;
        CHECK(!pa1.is_associated());
        pa1.bind_to(storage, storage + 6);
        CHECK(pa1.is_associated());
        pa1.nullify();
        CHECK(!pa1.is_associated());

        int x = 42;
        scalar_ptr<int> sp;
        CHECK(!sp.is_associated());
        sp = &x;
        CHECK(sp.is_associated());
        sp.nullify();
        CHECK(!sp.is_associated());
        CHECK_EQ(x, 42);

        // poly_array exposes nullify() & is_associated() without freeing target.
        farrs<f2c_i4, 2, 1> poly_target;
        poly_target(1) = 7;
        poly_target(2) = 9;
        auto i4_tag = poly_tag_scalar<f2c_i4, poly_integer, 4>();
        poly_array<1> poly = poly_array_view<1>(poly_target, i4_tag, {static_cast<ptrdiff_t>(1)});
        CHECK(poly.is_associated());
        poly.nullify();
        CHECK(!poly.is_associated());
        CHECK_EQ(poly_target(1), 7);
        CHECK_EQ(poly_target(2), 9);
    }

    // ── 2. Unified c_f_pointer on both ptr_array and fortran_array ──
    {
        double buf[6] = {10.0, 20.0, 30.0, 40.0, 50.0, 60.0};

        // 2a. initializer_list shape (2x3 column-major)
        fortran_array<double, 2> fa2{};
        c_f_pointer(static_cast<void*>(buf), fa2, {2, 3});
        CHECK(fa2.is_associated());
        CHECK_EQ(fa2.extent(0), static_cast<ptrdiff_t>(2));
        CHECK_EQ(fa2.extent(1), static_cast<ptrdiff_t>(3));
        CHECK_EQ(fa2.lbound(0), static_cast<ptrdiff_t>(1));
        CHECK_EQ(fa2.lbound(1), static_cast<ptrdiff_t>(1));
        CHECK_EQ(fa2(1, 1), 10.0);
        CHECK_EQ(fa2(2, 1), 20.0);
        CHECK_EQ(fa2(1, 2), 30.0);
        CHECK_EQ(fa2(2, 3), 60.0);

        ptr_array<double, 2> pa2;
        c_f_pointer(static_cast<void*>(buf), pa2, {2, 3});
        CHECK(pa2.is_associated());
        CHECK_EQ(pa2.extent(0), 2);
        CHECK_EQ(pa2.extent(1), 3);
        CHECK_EQ(pa2(1, 2), 30.0);
        CHECK_EQ(pa2(2, 3), 60.0);

        // 2b. ShapeArr with non-1 lower bound (0-based descriptor shape array)
        int shape_raw[2] = {3, 2};
        ptrdiff_t s_ext[1] = {2};
        ptrdiff_t s_lb[1] = {0};
        fortran_array<int, 1> shape_desc = fortran_array<int, 1>::from_contiguous(shape_raw, s_ext, s_lb);
        fortran_array<double, 2> fa2_b{};
        c_f_pointer(static_cast<void*>(buf), fa2_b, shape_desc);
        CHECK(fa2_b.is_associated());
        CHECK_EQ(fa2_b.extent(0), static_cast<ptrdiff_t>(3));
        CHECK_EQ(fa2_b.extent(1), static_cast<ptrdiff_t>(2));
        CHECK_EQ(fa2_b(3, 1), 30.0);
        CHECK_EQ(fa2_b(1, 2), 40.0);

        ptr_array<double, 2> pa2_b;
        c_f_pointer(static_cast<void*>(buf), pa2_b, shape_desc);
        CHECK(pa2_b.is_associated());
        CHECK_EQ(pa2_b.extent(0), 3);
        CHECK_EQ(pa2_b.extent(1), 2);
        CHECK_EQ(pa2_b(3, 1), 30.0);
        CHECK_EQ(pa2_b(1, 2), 40.0);

        // 2c. No-shape overload & null CPTR disassociation
        fortran_array<double, 1> fa1{};
        c_f_pointer(static_cast<void*>(buf), fa1);
        CHECK(fa1.is_associated());
        CHECK_EQ(fa1.extent(0), static_cast<ptrdiff_t>(1));
        CHECK_EQ(fa1(1), 10.0);

        c_f_pointer(nullptr, fa2, {2, 3});
        CHECK(!fa2.is_associated());
        c_f_pointer(nullptr, pa2, {2, 3});
        CHECK(!pa2.is_associated());
        c_f_pointer(nullptr, fa1);
        CHECK(!fa1.is_associated());
    }

    // ── 3. target_object(fortran_array) parity with c_loc & bind_to(T*, T*) ──
    {
        double buf[4] = {1.0, 2.0, 3.0, 4.0};
        fortran_array<double, 1> fa{};
        CHECK(target_object(fa) == nullptr);
        CHECK(target_object(fa) == c_loc(fa));

        fa.bind_to(buf, buf + 4);
        CHECK(fa.is_associated());
        CHECK_EQ(fa.extent(0), static_cast<ptrdiff_t>(4));
        CHECK_EQ(fa(1), 1.0);
        CHECK_EQ(fa(4), 4.0);
        CHECK(target_object(fa) == static_cast<void*>(buf));
        CHECK(target_object(fa) == c_loc(fa));
    }

    // ── 4. Character bind_to(fstrs_view) & bind_to(elem_substr_view) on fortran_array ──
    {
        char raw[12];
        std::memcpy(raw, "abcdEFGHijkl", 12);
        fstrs_view fv(raw, 4, 3);
        fortran_array<fstring<0>, 1> cfa{};
        cfa.bind_to(fv);
        CHECK(cfa.is_associated());
        CHECK_EQ(cfa.extent(0), static_cast<ptrdiff_t>(3));
        CHECK_EQ(cfa.elem_len_bytes(), static_cast<ptrdiff_t>(4));
        CHECK_EQ(std::string(cfa(1).data(), cfa(1).len()), std::string("abcd"));
        CHECK_EQ(std::string(cfa(2).data(), cfa(2).len()), std::string("EFGH"));
        CHECK_EQ(std::string(cfa(3).data(), cfa(3).len()), std::string("ijkl"));

        // Substring section binding: cfa_sub => fv(1:3)(2:3) (byte step = 4)
        fstrs_view::section fsec{raw, 4, 3, 4};
        auto sub = elem_substr_view<fstrs_view::section>(fsec, 2, 3);
        fortran_array<fstring<0>, 1> cfa_sub{};
        cfa_sub.bind_to(sub);
        CHECK(cfa_sub.is_associated());
        CHECK_EQ(cfa_sub.extent(0), static_cast<ptrdiff_t>(3));
        CHECK_EQ(cfa_sub.elem_len_bytes(), static_cast<ptrdiff_t>(2));
        CHECK_EQ(std::string(cfa_sub(1).data(), cfa_sub(1).len()), std::string("bc"));
        CHECK_EQ(std::string(cfa_sub(2).data(), cfa_sub(2).len()), std::string("FG"));
        CHECK_EQ(std::string(cfa_sub(3).data(), cfa_sub(3).len()), std::string("jk"));
    }

    // ── 5. Cross-container associated(p, target) parity ──
    {
        arr<int, 1> a({4});
        a(1) = 1; a(2) = 2; a(3) = 3; a(4) = 4;

        fortran_array<int, 1> fa{};
        ptr_array<int, 1> pa;
        fa.bind_to(a);
        pa.bind_to(a);

        CHECK(associated(fa, a));
        CHECK(associated(pa, a));
        CHECK(associated(fa, pa));
        CHECK(associated(pa, fa));
        CHECK(associated(fa, fa));

        // Disassociated target must answer FALSE even if stale/null pointers exist.
        ptr_array<int, 1> pa_null;
        fortran_array<int, 1> fa_null{};
        CHECK(!associated(fa, pa_null));
        CHECK(!associated(pa, fa_null));
        CHECK(!associated(fa_null, pa_null));
        CHECK(!associated(pa_null, fa_null));

        // Zero-sized pointer: 1-arg associated is TRUE, 2-arg with target is FALSE.
        arr<int, 1> a0(std::array<int, 1>{0});
        pa.bind_to(a0);
        CHECK(associated(pa));
        CHECK(!associated(pa, a0));
    }

    return rt_check::done();
}
