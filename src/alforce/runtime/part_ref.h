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
// ``to_arr()`` is rank-1 on purpose: this is the FLAT, column-major element
// order, which is the order every element-wise operator, comparison and
// intrinsic already walks (``arr::flat_elem``).  A rank-N base is walked
// through the same flat index, so ``a%c`` of a rank-2 ``a`` behaves
// element-by-element exactly as the rank-2 section does.  A context that
// needs the SHAPE as well (the copy-in temporary a descriptor is built
// over) asks ``to_arr_ranked()``, which is the same walk at the base's rank.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <array>
#include <cstddef>
#include <initializer_list>
#include <memory>       // std::addressof — see the constructor
#include <optional>
#include <tuple>        // std::tuple/std::apply — see part_ref_rows
#include <type_traits>
#include <utility>

namespace f2c {

// Shared element-stride adapter, defined after the array view types.
template<typename A>
inline ptrdiff_t elem_stride_of(const A& a, int d);

// The BASE's own shape, when it states one: ``arr`` / ``farrs_view`` /
// ``fortran_array`` do, a flat view does not.  Read through a trait so the
// part reference's rank and extents follow the base it was built over
// rather than answering the element count for every dimension.
template<typename B, typename = void>
struct _part_has_extent : std::false_type {};
template<typename B>
struct _part_has_extent<B, std::void_t<
    decltype(std::declval<const B&>().extent(0))>> : std::true_type {};
template<typename B, typename = void>
struct _part_rank : std::integral_constant<int, 1> {};
template<typename B>
struct _part_rank<B, std::void_t<decltype(B::_f2c_rank)>>
    : std::integral_constant<int, B::_f2c_rank> {};

template<typename Base, typename Acc>
struct part_ref_view {
    // A part reference IS a SECTION of its base (F2018 9.7.2 / 10.1.6, and
    // this file's own opening comment: "It is a SECTION, not a member").  It
    // states that here so every shape-keyed consumer takes the section route
    // — materialize through ``to_arr()``, the ONE element hook — instead of
    // reading ``data()[i]`` as element i.
    //
    // ``data()`` below is the FIRST element the accessor projects, and the
    // elements after it sit ``elem_stride()`` apart inside the BASE's
    // elements, so a flat run over ``data()`` reads the base's raw storage as
    // the component type.  An array CONSTRUCTOR did exactly that:
    // ``[x%z %re]`` over a ``complex`` array came back as ``[1, -1, 2, -2]``
    // — reals and imaginaries interleaved — where gfortran builds
    // ``[1, 2, 3, 4]`` (measured: gap_dg_actual_array_subref's
    // ``call fubar ([x%z %re], [x%z %im])``, STOP 31).
    static constexpr bool _f2c_is_array_section = true;
    Base* _base;
    // Set only when the base was handed over as an RVALUE (a SECTION
    // expression such as ``a(2:n,:)``, which is a temporary descriptor over
    // the base array's storage).  The view then OWNS that descriptor: it is
    // a pointer plus offsets, so copies alias the same storage and writes
    // through the view still land in the original array.  A plain container
    // stays referenced — copying an ``arr`` would duplicate its data and the
    // assignment would be lost.
    std::optional<Base> _owned;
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
        : _base(std::addressof(base)), _owned(), _acc(acc) {}

    part_ref_view(Base&& base, Acc acc)
        : _base(nullptr), _owned(std::move(base)), _acc(acc) {
        _base = std::addressof(*_owned);
    }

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
    // The PART's shape is the BASE's: ``a%i`` over ``type(x) :: a(0:5,2:8)``
    // is a rank-2 array of the same shape (F2018 9.4.2 / 10.1.6), so its
    // extent in dimension d is the base's.  Reporting the flat element count
    // for every d answered 42 for both dimensions of a 6x7 array, and
    // ``UBOUND(a%i)`` then had no (6,7) to report (measured: bound_5's
    // STOP 4).  A base that states no per-dimension extent (a flat view)
    // keeps the element count in its first dimension, which is what the
    // rank-one reading below always meant.
    int extent(int d) const {
        if constexpr (_part_has_extent<Base>::value) return _base->extent(d);
        else return d == 0 ? capacity() : 0;
    }
    // A part reference IS an array (F2018 9.4.2: ``a%c`` denotes the
    // component's whole array), and — being an EXPRESSION rather than a
    // whole array — its lower bound is 1 and its bounds are 1..extent
    // (F2018 16.9.109: LBOUND of anything that is not a whole array answers
    // 1).  Answering the BASE's lower bound instead made ``LBOUND(a%i)``
    // report the parent's declared bound and ``UBOUND(a%i)`` the parent's
    // bound plus this view's element count (measured: gfortran's bound_5
    // expects ``LBOUND(a%i) == (1,1)`` and ``UBOUND(a%i) == (6,7)`` over
    // ``type(x) :: a(0:5, 2:8)``; the runtime answered (0,0) and (41,…)).
    // The conclusion is the same one the section types state.
    int lbound(int) const { return 1; }
    static constexpr int _f2c_rank = _part_rank<Base>::value;

    // ── Element access ───────────────────────────────────────────
    // ``flat_elem`` is 0-based and is the interface every container in this
    // runtime shares (arr, farrs, farrs_view, fortran_array, ptr_array);
    // ``operator()`` is the 1-based Fortran spelling, so a subscripted part
    // reference (``a%c(i)``) lowers like any other element access.
    decltype(auto) flat_elem(int i) const {
        return _acc((*_base).flat_elem(i));
    }
    decltype(auto) operator()(int i) const { return flat_elem(i - 1); }

    // ── The ASSOCIATION this view IS ─────────────────────────────
    //
    // A part reference denotes elements that live INSIDE the base's, at a
    // constant offset and a constant distance apart, so it is an association
    // with somebody else's storage — the same shape ``ptr_array`` states
    // (``data()`` beside ``elem_stride()``).  Naming the pair here is what
    // keeps a descriptor built over the reference an ASSOCIATION instead of a
    // copy: ``poly_arr_of`` prefers an object that states its own stride
    // exactly because every other reading ``to_arr()`` MATERIALIZES, and a
    // descriptor pointed at that temporary dangles as soon as the statement
    // ends, while a dense walk over the base's elements reads the wrong ones.
    // (Measured: gap_dg_pointer_array_8's ``cptr(1:3) => tgt%der%r``, whose
    // ``int(cptr)`` read freed storage afterwards, STOP 5.)
    //
    // The distance between two consecutive components is the BASE element's
    // size — a layout fact of the derived type, not of the component — stated
    // in units of the COMPONENT, which is the unit every element walk in this
    // runtime steps in (``poly_array::_stride``, ``arr``'s strided view).
    value_type* data() const {
        if (capacity() == 0) return nullptr;
        return const_cast<value_type*>(
            std::addressof(_acc((*_base).flat_elem(0))));
    }
    // The BYTE distance between two consecutive elements of an array object,
    // read from the object's own statement of it.  A container states the
    // distance in ITS element type (``arr::elem_step``, one of the elements;
    // ``ptr_array::elem_stride``, likewise); an object that already IS a
    // part reference states it in the same units, and its distance is the one
    // the nested reference inherits — a component of a component sits
    // ``elem_stride`` of the INNER view times the inner element width apart,
    // not ``sizeof(inner element)``.
    //
    // Reading the base's own answer (rather than ``sizeof(elem_ref_t)``) is
    // what makes a NESTED part reference right: ``tgt%der%r`` over
    // ``array<thytype>`` has its elements one ``thytype`` apart, and the
    // inner ``%der`` view's element type (``mytype``) is not that distance
    // (measured: gap_dg_pointer_array_8's ``cptr(1:3) => tgt%der%r``, where
    // the descriptor stepped 2 floats instead of 4 and read the integers
    // between the reals, STOP 5).
    ptrdiff_t elem_stride() const { return elem_stride(0); }

    ptrdiff_t elem_stride(int d) const {
        const ptrdiff_t base_bytes = f2c::elem_stride_of(*_base, d)
            * static_cast<ptrdiff_t>(sizeof(std::decay_t<elem_ref_t>));
        return base_bytes / static_cast<ptrdiff_t>(sizeof(value_type));
    }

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

    // The same walk keeping the BASE's rank, for contexts that need the
    // SHAPE and not only the elements — the copy-in temporary an
    // assumed-shape dummy is associated through is the one of them
    // (F2018 15.5.5.2): its descriptor states an extent per dimension, so a
    // flat rank-1 temporary cannot describe ``a%c`` of a rank-2 ``a``.
    // ``extent(d)`` is this class's own statement of the shape (the base's),
    // and the flat order is column-major either way, so this is the same
    // element sequence in the array the reference DENOTES.
    template<int R = _part_rank<Base>::value>
    arr<value_type, R> to_arr_ranked() const {
        std::array<int, R> dims{};
        for (int d = 0; d < R; ++d) dims[d] = extent(d);
        arr<value_type, R> r(dims);
        const int n = capacity();
        value_type* __restrict rp = r.data();
        for (int i = 0; i < n; ++i) rp[i] = _acc((*_base).flat_elem(i));
        return r;
    }

    // A SECTION of the reference — ``T%c(lo:hi)``, where the range selects
    // elements of the part reference itself rather than characters.  The
    // result is the materialized rank-1 array, the same value form
    // ``to_arr()`` produces for the whole reference: a part reference is a
    // VIEW over the base's elements, so there is no storage of its own to
    // hand out as a slice.  The bounds are this view's own (1..extent, see
    // ``lbound``), so ``lbound``/``flat_elem`` remain the two accessors the
    // view states — there is no second mapping.
    arr<value_type, 1> slice(range r) const {
        // Fortran indices: the caller's bounds are against this view's OWN
        // lower bound, and ``lbound``/``flat_elem`` are the two accessors
        // the view already states.
        const int lb = lbound(0);
        const int lo = r.start == 0 ? lb : r.start;
        const int hi = r.end == 0 ? lb + capacity() - 1 : r.end;
        const int st = r.step == 0 ? 1 : r.step;
        int n = 0;
        for (int i = lo; (st > 0 ? i <= hi : i >= hi); i += st) ++n;
        arr<value_type, 1> out(n);
        // ``flat_elem`` is 0-based; ``out(k)`` would be the 1-based Fortran
        // accessor and would land one element high.
        for (int i = lo, k = 0; (st > 0 ? i <= hi : i >= hi); i += st, ++k)
            out.flat_elem(k) = _acc((*_base).flat_elem(i - lb));
        return out;
    }
    // The section spelled the way EVERY container in this runtime spells it
    // (``a({lo, hi})``, a braced range), so the lowering emits one form for
    // an element section whatever the base is.
    arr<value_type, 1> operator()(range r) const { return slice(r); }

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

// The same factory for a SECTION base (``a(2:n,:)%c``): the section is a
// temporary descriptor over the base array's storage, so ownership is moved
// into the view.  Restricted to rvalues so an lvalue still binds the
// reference overload above — a plain container must NOT be copied.
template<typename Base, typename Acc,
         std::enable_if_t<!std::is_lvalue_reference_v<Base>, int> = 0>
inline part_ref_view<Base, Acc> part_ref(Base&& base, Acc acc) {
    return part_ref_view<Base, Acc>(std::move(base), acc);
}

// ── A GROUP of part references over ONE base, walked ELEMENT-MAJOR ──
// ``a%i`` and ``a%c`` name two SECTIONS of the same array.  A construct that
// must visit them per ELEMENT — an I/O list, where F2018 12.6.4.8 makes an
// array of a derived type contribute each element's components in element
// order — cannot be built from one ``part_ref_view`` per component: writing
// them one after another walks the array once per component, which emits
// "every element's i, then every element's c".  Measured on
// gap_dg_array_memcpy_5: ``print *, a`` gave ``0 0 uvwxyz`` where gfortran
// gives ``0 uvw 0 xyz``.
//
// The group is the same lazy view, one rank up: the base is held once and
// every accessor is applied to the SAME element before the walk advances.
// It knows nothing about Fortran — the accessors are lambdas the lowering
// supplies — so the rule it implements is the container's ``flat_elem``
// order, which is the array element order every other path already uses.
template<typename Base, typename... Accs>
struct part_ref_rows {
    Base* _base;
    std::tuple<Accs...> _accs;

    part_ref_rows(Base& base, Accs... accs)
        : _base(std::addressof(base)), _accs(accs...) {}

    int size() const { return static_cast<int>(_base->size()); }

    // ``f(component)`` for every component of element 0, then element 1, ...
    template<typename F>
    void for_each(F&& f) const {
        const int n = size();
        for (int i = 0; i < n; ++i) {
            auto&& e = _base->flat_elem(i);
            std::apply([&](auto&... acc) { (f(acc(e)), ...); }, _accs);
        }
    }
};

// ``part_ref_rows(a, acc_i, acc_c)`` — see the class comment.
//
// The base is a FORWARDING reference, because an I/O list may name an
// ARRAY-VALUED expression (``write(u,'(...)') reshape(b(:), [2,6])%r``): the
// value is materialized as a temporary and handed here directly, and a
// ``Base&`` parameter refused the rvalue outright ("cannot bind non-const
// lvalue reference ... to an rvalue", measured: gap_dg_reshape,
// gap_dg_reshape_transpose_1).  The view keeps a POINTER to it, which is
// valid for exactly as long as the temporary is — the enclosing full
// expression, which is the whole statement that consumes the view.
template<typename Base, typename... Accs>
inline part_ref_rows<std::decay_t<Base>, Accs...> part_ref_rows_of(
        Base&& base, Accs... accs) {
    return part_ref_rows<std::decay_t<Base>, Accs...>(base, accs...);
}

// ── Comparison against a SCALAR ──────────────────────────────────
// ``a%c .ne. 0`` is an array-vs-scalar comparison, so the result is a
// LOGICAL array (F2018 10.1.5.2.2) — the same answer ``arr OP scalar``
// gives.  Only the arr-vs-scalar block exists in array_v2.h (keyed on the
// concrete ``arr`` type), so the view states its own.
// Both sides are materialized at the FLAT rank — this view's own — because
// an ARRAY operand (``a%c /= reshape(x, [2,2,3])``) states its own rank, and
// an ``arr<T,1> OP arr<T,3>`` pair has no candidate at all.  The flat
// (column-major element) order is the ONE order every operand here shares,
// which is exactly the rule ``_cmp_common_rank`` applies to the to_arr()
// family; restating it here keeps this header's comparisons consistent with
// them instead of adding a second, rank-blind overload set.
// An operand of a part-reference comparison, at the FLAT rank: an ARRAY is
// materialized through the runtime's own hook (so a rank-N operand becomes
// the same rank-1 container this view is), and a SCALAR is returned as it
// stands.
template<typename S, std::enable_if_t<_has_to_arr<std::decay_t<S>>::value,
                                      int> = 0>
inline auto _pr_flat(const S& s) {
    auto a = s.to_arr();
    using _T = typename decltype(a)::value_type;
    // OWNING, deliberately: ``to_arr()`` on an ``arr`` returns a REFERENCE
    // to that very object, so a view built over it would point into a
    // temporary whose lifetime ends with this function (measured: every
    // element compared unequal — garbage bytes read from freed storage).
    // A rank-1 container of the same elements is what the comparison needs
    // anyway: the other side is this view's own flat ``to_arr()``.
    const int n = static_cast<int>(a.capacity());
    arr<_T, 1> r;
    r._dims[0] = n;
    r._lb.fill(1);
    r._data.resize(static_cast<std::size_t>(n));
    r._p = r._data.data();
    const _T* __restrict sp = a.data();
    _T* __restrict rp = r._data.data();
    for (int i = 0; i < n; ++i) rp[i] = sp[i];
    return r;
}
template<typename S, std::enable_if_t<!_has_to_arr<std::decay_t<S>>::value,
                                      int> = 0>
inline const S& _pr_flat(const S& s) { return s; }

// Is this operand itself a part reference?  A comparison between two of them
// (``a%c /= b%c``) has BOTH sides array-shaped, so each of the two overloads
// below would match it — one taking the left operand as the view and the
// other the right — and the call is ambiguous.  It is the same element-wise
// comparison of two flat arrays either way, so it takes its own overload.
template<typename S>
struct _is_part_ref : std::false_type {};
template<typename Base, typename Acc>
struct _is_part_ref<part_ref_view<Base, Acc>> : std::true_type {};

template<typename Base, typename Acc>
struct array_traits<part_ref_view<Base, Acc>> {
    using _pv = part_ref_view<Base, Acc>;
    static constexpr bool is_array = true;
    using value_type = typename _pv::value_type;
    static constexpr int static_parent_rank = _part_rank<Base>::value;
    static constexpr int static_result_rank = _part_rank<Base>::value;
    static constexpr bool is_contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool is_writable =
        std::is_assignable_v<decltype(std::declval<const _pv&>().flat_elem(0)), value_type>;
    static constexpr bool is_section = true;
    static constexpr bool is_lazy_expr = false;
    static int runtime_rank(const _pv&) { return static_result_rank; }
    static std::size_t size(const _pv& a) {
        const int n = a.size();
        return n > 0 ? static_cast<std::size_t>(n) : 0;
    }
    static std::ptrdiff_t extent(const _pv& a, int d) {
        return static_cast<std::ptrdiff_t>(a.extent(d));
    }
    static std::ptrdiff_t lbound(const _pv& a, int d) {
        return static_cast<std::ptrdiff_t>(a.lbound(d));
    }
    static bool runtime_contiguous(const _pv&) { return false; }
    static decltype(auto) flat_elem(const _pv& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    template<bool W = is_writable, std::enable_if_t<W, int> = 0>
    static decltype(auto) flat_elem_mut(_pv& a, std::size_t i) {
        return a.flat_elem(static_cast<int>(i));
    }
    static arr<value_type, 1> copy_owned_flat(const _pv& a) { return a.to_arr(); }
};

#define F2C_PART_REF_CMP_SCALAR(OP)                                           \
    template<typename Base, typename Acc, typename S,                          \
             std::enable_if_t<!_is_part_ref<std::decay_t<S>>::value, int> = 0> \
    inline auto operator OP(const part_ref_view<Base, Acc>& a, const S& s) {   \
        return a.to_arr() OP _pr_flat(s);                                      \
    }                                                                          \
    template<typename Base, typename Acc, typename S,                          \
             std::enable_if_t<!_is_part_ref<std::decay_t<S>>::value, int> = 0> \
    inline auto operator OP(const S& s, const part_ref_view<Base, Acc>& a) {   \
        return _pr_flat(s) OP a.to_arr();                                      \
    }                                                                          \
    template<typename B1, typename A1, typename B2, typename A2>               \
    inline auto operator OP(const part_ref_view<B1, A1>& a,                    \
                            const part_ref_view<B2, A2>& b) {                  \
        return a.to_arr() OP b.to_arr();                                       \
    }
F2C_PART_REF_CMP_SCALAR(==)
F2C_PART_REF_CMP_SCALAR(!=)
F2C_PART_REF_CMP_SCALAR(<)
F2C_PART_REF_CMP_SCALAR(>)
F2C_PART_REF_CMP_SCALAR(<=)
F2C_PART_REF_CMP_SCALAR(>=)
#undef F2C_PART_REF_CMP_SCALAR

// ── Logical NOT of a part reference, elementally ────────────────────
// ``.NOT. x%c`` over an array of derived type is a LOGICAL array operation
// (F2018 10.1.5), and the view's flat materialization is exactly the operand
// ``arr``'s own ``operator!`` takes — the same one-rule answer the
// comparison set above gives.  Without it ``any(.not. results%outcome)`` had
// no candidate (measured: gap_dg_finalize_50, "no match for 'operator!'").
template<typename Base, typename Acc>
inline auto operator!(const part_ref_view<Base, Acc>& a) {
    return !a.to_arr();
}

// ── ALLOCATED of a part reference ───────────────────────────────────
// ``ALLOCATED(x%a)`` asks the COMPONENT's allocation status, and the
// component is what the accessor projects — one per base element.  A
// component that is itself an array is one entry per element, so the
// question is asked of the first element: the form the standard allows is a
// SCALAR allocatable component, and the scalar is modelled here as a
// one-element array.  Asking the view (no such overload) failed to compile
// (measured: gap_dg_class_48's ``allocated(one%a%x)``).
template<typename Base, typename Acc>
inline f2c_l4 allocated(const part_ref_view<Base, Acc>& a) {
    return allocated(a.flat_elem(0));
}

// ── A POINTER bound to a whole-array part reference ─────────────────
// ``vtab%rvar => x%r`` associates a pointer array with an array of the
// COMPONENT (F2018 9.7.2 makes the reference an array).  The components sit
// at a constant offset inside consecutive base elements, so the association
// is the base's storage walked at that stride — which is exactly what
// ``ptr_array`` records.  Declared in f2c_ptr_array.h, beside the other
// bindings, and defined here where the view's element access is complete.
template<typename T, int Rank>
template<typename Base, typename Acc, typename Elem, typename>
inline void ptr_array<T, Rank>::bind_to(
        const part_ref_view<Base, Acc>& target) {
    using _Elem = std::decay_t<decltype(target.flat_elem(0))>;
    const int n = target.capacity();
    if constexpr (std::is_same_v<_Elem, T>) {
        T* first = n > 0 ? std::addressof(target.flat_elem(0)) : nullptr;
        data_ = first;
        size_ = static_cast<std::size_t>(n > 0 ? n : 0);
        assoc_ = true;
        owns_ = false;
        // The step from one projected element to the next, in elements of T: the
        // component's offset is the same in every base element, so two
        // consecutive addresses state it exactly (an EMPTY or one-element view
        // has no step to state and answers 1, which addresses nothing).
        stride_ = 1;
        if (n > 1) {
            T* second = std::addressof(target.flat_elem(1));
            stride_ = static_cast<int>(second - first);
        }
    } else {
        size_ = static_cast<std::size_t>(n > 0 ? n : 0);
        assoc_ = n > 0;
        owns_ = false;
        if (n <= 0) {
            data_ = nullptr;
            stride_ = 1;
        } else {
            const auto w0 = target.flat_elem(0);
            data_ = reinterpret_cast<T*>(const_cast<char*>(w0.data()));
            if constexpr (_ptr_runtime_char_v<T>) {
                if (!len_bound_) elem_ = w0.capacity();
            }
            const std::size_t w = _elem_span() ? _elem_span() : 1;
            if (n > 1) {
                const auto w1 = target.flat_elem(1);
                stride_ = static_cast<int>(
                    (static_cast<const char*>(w1.data())
                     - static_cast<const char*>(w0.data()))
                    / static_cast<ptrdiff_t>(w));
            } else {
                stride_ = 1;
            }
        }
    }
    lb_ = 1;
    for (int k = 0; k < 7; ++k) lbs_[k] = 1;
    constexpr int _r = part_ref_view<Base, Acc>::_f2c_rank;
    int _e[7] = {0, 0, 0, 0, 0, 0, 0};
    for (int k = 0; k < _r && k < 7; ++k) _e[k] = target.extent(k);
    set_shape(_r > 0 ? _r : 1, _e);
}

// Mirror of ptr_array<T>::bind_to(part_ref_view) above for a native-Fortran
// pointer array descriptor component (``p => a%comp``).  Declared in
// fortran_descriptor.h, defined here where part_ref_view is complete.
template<typename T, int Rank>
template<typename Base, typename Acc>
inline void fortran_array<T, Rank>::bind_to(
        const part_ref_view<Base, Acc>& target) {
    using _Elem = std::decay_t<decltype(target.flat_elem(0))>;
    const int n = target.capacity();
    ptrdiff_t extents[Rank];
    ptrdiff_t lbs[Rank];
    for (int k = 0; k < Rank; ++k) {
        extents[k] = target.extent(k);
        lbs[k] = 1;
    }
    if constexpr (std::is_same_v<_Elem, T>) {
        T* first = n > 0 ? std::addressof(target.flat_elem(0)) : nullptr;
        ptrdiff_t steps[Rank];
        ptrdiff_t base_step = 1;
        if (n > 1) {
            T* second = std::addressof(target.flat_elem(1));
            base_step = static_cast<ptrdiff_t>(second - first);
        }
        steps[0] = base_step;
        for (int k = 1; k < Rank; ++k)
            steps[k] = steps[k - 1] * extents[k - 1];
        _rebind_from(from_strides(first, extents, lbs, steps));
    } else {
        if (n <= 0) {
            _rebind_from(fortran_array{});
            return;
        }
        const auto w0 = target.flat_elem(0);
        T* first = reinterpret_cast<T*>(const_cast<char*>(w0.data()));
        const std::size_t w = static_cast<std::size_t>(w0.capacity());
        ptrdiff_t steps[Rank];
        ptrdiff_t base_step = 1;
        if (n > 1 && w > 0) {
            const auto w1 = target.flat_elem(1);
            base_step = static_cast<ptrdiff_t>(
                (static_cast<const char*>(w1.data())
                 - static_cast<const char*>(w0.data()))
                / static_cast<ptrdiff_t>(w));
        }
        steps[0] = base_step;
        for (int k = 1; k < Rank; ++k)
            steps[k] = steps[k - 1] * extents[k - 1];
        _rebind_from(from_strides(first, extents, lbs, steps, w));
    }
}

}  // namespace f2c
