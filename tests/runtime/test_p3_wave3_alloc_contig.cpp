// Runtime contract tests for H2 contiguous ALLOCATABLE descriptor mirror
// (f2c::array<T, Rank, f2c::alloc> / f2c::fortran_array_alloc<T, Rank>).

#include "runtime/common.h"
#undef NDEBUG
#include <cassert>
#include <cmath>
#include <cstdio>
#include <type_traits>

static bool near(double a, double b, double tol = 1e-12) {
    return std::fabs(a - b) <= tol;
}

static void pass_as_abi_ref(f2c::array<double, 2, f2c::abi>& ref) {
    assert(ref.is_allocated());
    assert(ref.extent(0) == 2 && ref.extent(1) == 3);
    ref(2, 3) = 777.0;
}

int main() {
    // 1. Byte-exact ABI identity with f2c::array<T, Rank, f2c::abi>.
    static_assert(sizeof(f2c::array<double, 1, f2c::alloc>) == sizeof(f2c::array<double, 1, f2c::abi>));
    static_assert(sizeof(f2c::array<double, 4, f2c::alloc>) == sizeof(f2c::array<double, 4, f2c::abi>));
    static_assert(alignof(f2c::array<double, 4, f2c::alloc>) == alignof(f2c::array<double, 4, f2c::abi>));
    static_assert(std::is_standard_layout_v<f2c::array<double, 4, f2c::alloc>>);
    static_assert(f2c::is_abi_descriptor<f2c::array<double, 4, f2c::alloc>>::value);
    static_assert(f2c::is_array_descriptor<f2c::array<double, 4, f2c::alloc>>::value);
    static_assert(f2c::array_traits<f2c::array<double, 4, f2c::alloc>>::is_contiguous_static);

    // 2. Value-initialization `= {}` starts unallocated; resize/indexing/lbounds work.
    f2c::array<double, 2, f2c::alloc> a = {};
    assert(!a.is_allocated());
    assert(a.contiguous());
    assert(a._elem_span() == static_cast<ptrdiff_t>(sizeof(double)));
    a.resize(2, 3);
    assert(a.is_allocated());
    for (int j = 1; j <= 3; ++j)
        for (int i = 1; i <= 2; ++i)
            a(i, j) = i * 10.0 + j;
    assert(near(a(1, 1), 11.0));
    assert(near(a(2, 3), 23.0));

    // 3. Implicit derived-to-base conversion to f2c::array<T, Rank, f2c::abi>& (no UB).
    pass_as_abi_ref(a);
    assert(near(a(2, 3), 777.0));

    // 4. Deep copy assignment + move_alloc.
    f2c::array<double, 2, f2c::alloc> b = {};
    b = a;
    assert(b.base() != a.base());
    assert(near(b(2, 3), 777.0));
    b(2, 3) = 1.0;
    assert(near(a(2, 3), 777.0));

    f2c::array<double, 2, f2c::alloc> c = {};
    f2c::move_alloc(b, c);
    assert(!b.is_allocated() && c.is_allocated() && near(c(2, 3), 1.0));

    // 5. 4D indexing + single-all_bound section_view_1d + matmul + sum/size.
    f2c::array<double, 4, f2c::alloc> d4 = {};
    d4.resize(3, 2, 2, 2);
    for (int l = 1; l <= 2; ++l)
        for (int k = 1; k <= 2; ++k)
            for (int j = 1; j <= 2; ++j)
                for (int i = 1; i <= 3; ++i)
                    d4(i, j, k, l) = 1000.0 * l + 100.0 * k + 10.0 * j + i;
    auto sl = d4(f2c::sec::all, 2, 1, 2);
    static_assert(std::is_same_v<decltype(sl), f2c::section_view_1d<double, 4, true>>);
    assert(sl.contiguous() && sl.size() == 3);
    assert(near(sl.flat_elem(0), 2121.0) && near(sl.flat_elem(2), 2123.0));
    assert(f2c::size<f2c_i4>(d4) == 24);

    // 6. 1D non-1 lower bound + matmul(alloc, alloc).
    f2c::array<double, 1, f2c::alloc> v = {};
    v.resize(3);
    v.set_lbound(0, 0);
    v(0) = 1.0; v(1) = 2.0; v(2) = 3.0;
    assert(near(f2c::sum(v), 6.0));

    f2c::array<double, 2, f2c::alloc> m = {};
    m.resize(3, 3);
    for (int j = 1; j <= 3; ++j)
        for (int i = 1; i <= 3; ++i)
            m(i, j) = (i == j) ? 2.0 : 0.0;
    auto mv = f2c::matmul(m, v);
    assert(near(mv(1), 2.0) && near(mv(2), 4.0) && near(mv(3), 6.0));

    // 4b. Unallocated assign_component and abi = alloc deep copy must deallocate cleanly.
    f2c::array<double, 2, f2c::alloc> unalloc_src = {};
    f2c::array<double, 2, f2c::alloc> dst_comp = {};
    dst_comp.resize(2, 2);
    dst_comp.assign_component(unalloc_src);
    assert(!dst_comp.is_allocated());
    f2c::array<double, 2, f2c::abi> abi_dst = {};
    abi_dst.resize(2, 2);
    abi_dst = unalloc_src;
    assert(!abi_dst.is_allocated());

    // 7. Generic overload / trait parity with fortran_array:
    //    ac_values (including derived-type elements), value_of (deep copy),
    //    _is_packed_char_desc_v, sprintf_builder, and io_item_length.
    struct Item { int k; double w; };
    f2c::array<Item, 1, f2c::alloc> items = {};
    items.resize(2);
    items(1) = Item{10, 1.5};
    items(2) = Item{20, 2.5};
    auto combined = f2c::ac_values<Item>(std::make_tuple(items, Item{30, 3.5}));
    assert(combined.capacity() == 3);
    assert(combined(1).k == 10 && combined(2).k == 20 && combined(3).k == 30);

    auto v_copy = f2c::value_of(v);
    v_copy(1) = 99.0;
    assert(near(v(0), 1.0));  // deep copy, not aliased!

    static_assert(f2c::_is_packed_char_desc_v<f2c::array<f2c::fstring<0>, 1, f2c::alloc>>);
    f2c::array<double, 1, f2c::alloc> v1 = {};
    v1.resize(3);
    v1(1) = 1.0; v1(2) = 2.0; v1(3) = 3.0;
    f2c::fstring<32> buf{};
    f2c::sprintf(buf, "(3F6.1)"), v1;
    assert(buf.to_string().find("1.0") != std::string::npos);
    assert(buf.to_string().find("3.0") != std::string::npos);
    assert(f2c::io_item_length(v1) == 3 * static_cast<long long>(sizeof(double)));
    v1.deallocate();
    items.deallocate();

    a.deallocate();
    c.deallocate();
    d4.deallocate();
    v.deallocate();
    m.deallocate();
    std::printf("PASS: test_p3_wave3_alloc_contig\n");
    return 0;
}
