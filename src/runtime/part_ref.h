// ═══════════════════════════════════════════════════════════════
// alforce runtime — whole-array PART REFERENCE  (F2018 9.7.2 / 10.1.6)
//
//   Fortran:   type(t), dimension(2) :: a
//              a%c = 0            ! a(1)%c = 0 ; a(2)%c = 0
//              x = a%c            ! the array [a(1)%c, a(2)%c]
//
// When the BASE object of a part reference is an ARRAY and the component is
// scalar, the part reference denotes an ARRAY — of the component type, with
// the base's rank and shape.  It is a SECTION, not a member: ``a%c`` is a
// strided walk over ``a``'s elements, and ``a.c`` (what the converter used
// to emit) is not a member of the container at all, so every such reference
// failed to compile:
//
//   error: 'f2c::array<my_type>' {aka 'struct f2c::arr<my_type, 1>'}
//          has no member named 'c'
//
// This header gives that section a lazy, assignable, materializable view.
// The two halves of the Fortran meaning are the two halves of the class:
//
//   * it is an ARRAY (right-hand side, comparison, intrinsic argument) —
//     served by ``to_arr()``, the runtime's ONE array-operand hook
//     (``_has_to_arr`` in array_v2.h), so every to_arr()-keyed element-wise
//     operator and comparison accepts it without a new overload;
//   * it is a SECTION OF THE BASE (left-hand side of an assignment) — served
//     by the assignment operators, which walk the base and write each
//     element through the accessor.  Materialsing here would silently write
//     into a copy, which is why an expression form alone is not enough.
//
// The shape is rank-1 on purpose: this is the FLAT, column-major element
// order, which is the order every element-wise operator, comparison and
// intrinsic already walks (``arr::flat_elem``).  A rank-N base is walked
// through the same flat index, so ``a%c`` of a rank-2 ``a`` behaves
// element-by-element exactly as the rank-2 section does.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstddef>
#include <initializer_list>
#include <memory>       // std::addressof — see the constructor
#include <type_traits>
#include <utility>

namespace f2c {

template<typename Base, typename Acc>
struct part_ref_view {
    Base* _base;
    Acc   _acc;

    // The element the accessor receives, and the value it projects.  Both
    // are read off the accessor itself, so the view never names the derived
    // type or the component — the same reason ``_member_c_array_extents``
    // resolves every member through its declared type rather than by name.
    using elem_ref_t = decltype(std::declval<Base&>().flat_elem(0));
    using value_type = std::decay_t<decltype(std::declval<Acc&>()(
        std::declval<elem_ref_t>()))>;

    // ``std::addressof``, never ``&base``: the array containers overload
    // ``operator&`` to yield their DATA pointer (the Fortran convention
    // ``&a`` is the address of the array's first element), so ``&base``
    // would be an element pointer and the view would walk the wrong
    // object.
    part_ref_view(Base& base, Acc acc)
        : _base(std::addressof(base)), _acc(acc) {}

    // ── Shape ────────────────────────────────────────────────────
    // ``size()``, not ``capacity()``: the four container families of this
    // runtime do not agree on ``capacity()`` — ``arr`` / ``farrs`` /
    // ``farrs_view`` / ``ptr_array`` have it, the native-Fortran DESCRIPTOR
    // mirror (``fortran_array``, what a converted unit declares for an
    // ALLOCATABLE/POINTER array and what an assumed-shape dummy binds to)
    // does not, and a part reference's base may be any of them.  Every one
    // of them has ``size()``, and ``arr::size()`` IS ``capacity()``, so the
    // count is the same answer through the interface they share.
    int capacity() const { return static_cast<int>(_base->size()); }
    int size() const { return capacity(); }
    int extent(int) const { return capacity(); }

    // ── Element access ───────────────────────────────────────────
    // ``flat_elem`` is 0-based and is the interface every container in this
    // runtime shares (arr, farrs, farrs_view, fortran_array, ptr_array);
    // ``operator()`` is the 1-based Fortran spelling, so a subscripted part
    // reference (``a%c(i)``) lowers like any other element access.
    decltype(auto) flat_elem(int i) const {
        return _acc((*_base).flat_elem(i));
    }
    decltype(auto) operator()(int i) const { return flat_elem(i - 1); }

    // ── Value form ───────────────────────────────────────────────
    // The materialized ARRAY the reference denotes.  This is what makes the
    // view usable anywhere Fortran allows the section, and what the
    // to_arr()-keyed element-wise operators below reach.
    arr<value_type, 1> to_arr() const {
        const int n = capacity();
        arr<value_type, 1> r(n);
        value_type* __restrict rp = r.data();
        for (int i = 0; i < n; ++i) rp[i] = _acc((*_base).flat_elem(i));
        return r;
    }

    // ── Assignment (the reference is a SECTION of the base) ──────
    // Broadcast: ``a%c = 0`` fills every element's component.
    part_ref_view& operator=(const value_type& v) {
        const int n = capacity();
        for (int i = 0; i < n; ++i) flat_elem(i) = v;
        return *this;
    }
    // Array constructor on the right: ``a%c = (/ 12, 2 /)``.
    part_ref_view& operator=(std::initializer_list<value_type> il) {
        const int n = capacity();
        int i = 0;
        for (const auto& v : il) {
            if (i >= n) break;
            flat_elem(i++) = static_cast<value_type>(v);
        }
        return *this;
    }
    // Any array operand on the right — an ``arr``, a section, another part
    // reference, a native descriptor mirror — through the same to_arr()
    // hook, so "assign an array to a part reference" needs no overload per
    // container pair.  The copy is element-wise in FLAT order.
    template<typename V, typename AV = decltype(std::declval<const V&>().to_arr()),
             std::enable_if_t<!std::is_same_v<std::decay_t<V>, part_ref_view>,
                              int> = 0>
    part_ref_view& operator=(const V& src) {
        auto sv = src.to_arr();
        const int n = capacity();
        const int m = static_cast<int>(sv.capacity());
        const int k = n < m ? n : m;
        const auto* sp = sv.data();
        for (int i = 0; i < k; ++i)
            flat_elem(i) = static_cast<value_type>(sp[i]);
        return *this;
    }
    // ``b%c = a%c`` — declared so the implicit member-wise copy (which would
    // rebind the base POINTER and write nothing) never wins.
    part_ref_view& operator=(const part_ref_view& src) {
        const int n = capacity();
        const int m = src.capacity();
        const int k = n < m ? n : m;
        for (int i = 0; i < k; ++i)
            flat_elem(i) = static_cast<value_type>(src.flat_elem(i));
        return *this;
    }

    // ── Compound assignment: ``a%c = a%c + b`` (MITC-shaped) ─────
    template<typename V>
    part_ref_view& operator+=(const V& rhs) { return _accum(rhs, 1); }
    template<typename V>
    part_ref_view& operator-=(const V& rhs) { return _accum(rhs, -1); }

private:
    template<typename V>
    part_ref_view& _accum(const V& rhs, int sign) {
        const int n = capacity();
        if constexpr (_has_to_arr<std::decay_t<V>>::value) {
            auto sv = rhs.to_arr();
            const int m = static_cast<int>(sv.capacity());
            const int k = n < m ? n : m;
            const auto* sp = sv.data();
            for (int i = 0; i < k; ++i)
                flat_elem(i) = static_cast<value_type>(
                    flat_elem(i) + sign * static_cast<value_type>(sp[i]));
        } else {
            for (int i = 0; i < n; ++i)
                flat_elem(i) = static_cast<value_type>(
                    flat_elem(i) + sign * static_cast<value_type>(rhs));
        }
        return *this;
    }
public:
};

// ── Factory ──────────────────────────────────────────────────────
// ``part_ref(a, [](auto& _e) -> decltype(auto) { return _e.c; })``
//
// The accessor is a lambda rather than a member POINTER so the lowering
// never has to name the derived type in C++ — the same reason the implied-DO
// projection passes a lambda instead of a member name.
template<typename Base, typename Acc>
inline part_ref_view<Base, Acc> part_ref(Base& base, Acc acc) {
    return part_ref_view<Base, Acc>(base, acc);
}

// ── Comparison against a SCALAR ──────────────────────────────────
// ``a%c .ne. 0`` is an array-vs-scalar comparison, so the result is a
// LOGICAL array (F2018 10.1.5.2.2) — the same answer ``arr OP scalar``
// gives.  Only the arr-vs-scalar block exists in array_v2.h (keyed on the
// concrete ``arr`` type), so the view states its own.
#define F2C_PART_REF_CMP_SCALAR(OP)                                           \
    template<typename Base, typename Acc, typename S>                          \
    inline auto operator OP(const part_ref_view<Base, Acc>& a, const S& s) {   \
        return a.to_arr() OP s;                                                \
    }                                                                          \
    template<typename Base, typename Acc, typename S>                          \
    inline auto operator OP(const S& s, const part_ref_view<Base, Acc>& a) {   \
        return s OP a.to_arr();                                                \
    }
F2C_PART_REF_CMP_SCALAR(==)
F2C_PART_REF_CMP_SCALAR(!=)
F2C_PART_REF_CMP_SCALAR(<)
F2C_PART_REF_CMP_SCALAR(>)
F2C_PART_REF_CMP_SCALAR(<=)
F2C_PART_REF_CMP_SCALAR(>=)
#undef F2C_PART_REF_CMP_SCALAR

}  // namespace f2c
