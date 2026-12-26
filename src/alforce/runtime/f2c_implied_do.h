// ═══════════════════════════════════════════════════════════════
// alforce runtime — Implied-DO construct
//
// Simulates Fortran implied-DO: (expr, var=start, end [, step])
// Allows generated C++ to mirror Fortran structure:
//
//   Fortran:  write(6, '(2i4)') (nums(i), i=1,2)
//   C++:      f2c::write_fmt(6, "(2i4)", f2c::ido(1,2, [&](int i){ return nums[i-1]; }));
//
// Nested implied-DO support:
//   Fortran:  ((i*10+j, i=1,2), j=3,4)
//   C++:      f2c::ido(3,4, [&](int j){
//               return f2c::ido(1,2, [&](int i){ return i*10+j; });
//             })
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <tuple>
#include <utility>
#include <type_traits>
#include <vector>

namespace f2c {

// ── The array container, named only ────────────────────────────
// ``implied_do::to_arr()`` and ``to_array`` below both RETURN an
// ``arr<value_type, 1>``; the full definition lives in array_v2.h and is
// reached through fortran_descriptor.h.  Declared here so this header can
// name the type without depending on the container's own header.
template<typename T, int N> struct arr;

// ── Trait to detect implied_do (must be before implied_do) ────

template<typename T> struct is_implied_do : std::false_type {};
template<typename T> struct is_tuple : std::false_type {};
template<typename... Ts> struct is_tuple<std::tuple<Ts...>> : std::true_type {};

// Trait: an ARRAY-VALUED ac-value — it carries its own element count and
// storage (``f2c::arr``, a section proxy, a descriptor view, an array-valued
// call's result).
//
// The discriminator is ``_f2c_rank``, the constant every ARRAY representation
// carries: ``data()`` + ``capacity()`` alone also describe a CHARACTER scalar
// (``fstring_view`` answers both, with capacity() its ELEMENT LENGTH), and
// flattening one of those would turn a character ac-value into an array of
// its characters.
template<typename T, typename = void>
struct is_ac_array_value : std::false_type {};
//: Does *T* declare the section marker?  A section's ``data()`` is its flat
//: buffer only when the section is UNIT-STRIDE (the container asserts exactly
//: that); a REVERSED section (``c(3:2:-1,:)``) has no contiguous run and
//: aborted there (measured: gap_dg_array_initializer_2's
//: ``reshape((/c(3:2:-1,:)/),(/2,3/))``).  It must materialize through
//: ``to_arr()``, so it is excluded from this walk.
template<typename T, typename = void>
struct _ac_is_section : std::false_type {};
template<typename T>
struct _ac_is_section<T, std::void_t<decltype(
    std::decay_t<T>::_f2c_is_array_section)>> : std::true_type {};

template<typename T>
struct is_ac_array_value<T, std::void_t<
    decltype(std::integral_constant<int, std::decay_t<T>::_f2c_rank>{}),
    decltype(std::declval<const T&>().data()),
    decltype(std::declval<const T&>().capacity())>>
    : std::bool_constant<!_ac_is_section<T>::value> {};

//: The TYPED element pointer and element count of an array-shaped ac-value.
//:
//: ``data()`` alone is enough only when the container's storage IS its
//: elements.  A ``poly_array`` keeps each element behind the array's own
//: dynamic-type tag and answers ``data()`` with a ``void*``, so walking
//: ``val.data()[i]`` was pointer arithmetic on ``void*`` — "'void*' is not a
//: pointer-to-object type" (measured: gap_dg_dependency_60's
//: ``z%a = [t(1),t(2),t(3)]``).
//:
//: These primary templates are the generic answer; headers that know a
//: representative's own typed view specialize them (``fortran_descriptor.h``
//: for ``fortran_array``, ``f2c_class_desc.h`` for ``poly_array``).  The
//: specializations are what ``visit_implied_value`` below actually reaches —
//: instantiation happens at the END of the translation unit, where every
//: header has been seen — so declaring them here costs nothing and keeps the
//: dispatcher independent of which header happens to be included first.
template<typename V>
inline auto ac_value_data(const V& v) { return v.data(); }
template<typename V>
inline auto ac_value_count(const V& v) { return v.capacity(); }

// The LEAF type of a (possibly nested) generator — declared here and defined
// after ``implied_do`` (its specializations name the generator's own
// ``value_type``).  ``implied_do`` materializes at this type, not at
// ``value_type``: for an array-valued ac-value the walk visits ELEMENTS, so
// a buffer of ``value_type`` would hold one array per element.
template<typename T, typename = void>
struct implied_leaf { using type = std::decay_t<T>; };
template<typename T> using implied_leaf_t = typename implied_leaf<T>::type;

template<typename T, typename Visitor>
inline void visit_implied_value(T&& val, Visitor&& visit) {
    using value_t = std::decay_t<T>;
    if constexpr (is_implied_do<value_t>::value) {
        val.for_each(std::forward<Visitor>(visit));
    } else if constexpr (is_tuple<value_t>::value) {
        std::apply([&](auto&&... elems) {
            (visit_implied_value(std::forward<decltype(elems)>(elems), visit), ...);
        }, std::forward<T>(val));
    } else if constexpr (is_ac_array_value<value_t>::value) {
        // An ac-value that is an ARRAY contributes ALL its elements, in array
        // element order (F2018 7.4.4.2: the constructor's values are the
        // ac-values concatenated).  Visiting it as ONE value made the
        // constructor an array of arrays — ``(/ abs((/ ((/ i, i, -i*2 /),
        // i = 1, n /)) /)`` produced ``arr<arr<int,1>>`` against a plain
        // integer array (measured: gap_dg_array_constructor_10).
        //
        // The elements are read through ``d[i]`` where *d* is ``data()``.
        // That is only a typed pointer when the container's storage IS its
        // elements: a ``poly_array`` keeps each element behind the array's
        // dynamic-type tag and its ``data()`` is a ``void*``, so the direct
        // spelling was pointer arithmetic on ``void*`` — "'void*' is not a
        // pointer-to-object type" (measured: gap_dg_dependency_60's
        // ``z%a = [t(1),t(2),t(3)]``).  ``ac_value_data`` is the ONE place
        // that answers "the typed element pointer of an array value" (it
        // already specialises ``fortran_array`` and ``poly_array``), so the
        // walk asks it instead of reaching for ``data()`` itself.
        const int _n = static_cast<int>(ac_value_count(val));
        const auto* _d = ac_value_data(val);
        for (int _i = 0; _i < _n; ++_i) visit(_d[_i]);
    } else {
        visit(std::forward<T>(val));
    }
}

// ── Implied-DO range ───────────────────────────────────────────
// Wraps a callable that produces values for each iteration

template<typename Func, typename T = int>
struct implied_do {
    // The control-variable TYPE, not a fixed ``int``: Fortran's implied-DO
    // bounds carry whatever integer kind the loop variable has, and
    // ``(i, i = 10000000000_8, ...)`` truncated to ``int`` yields a
    // nonsensical (often empty) range — measured as a null data() buffer
    // reaching a callee.  ``ido`` deduces T from the bound arguments.
    T start, end, step;
    Func func;

    implied_do(T s, T e, T st, Func f)
        : start(s), end(e), step(st), func(f) {}

    // ── Materializing accessor ────────────────────────────────────
    //
    // An implied-DO is a GENERATOR: it holds a callable and produces values
    // on demand, so it has no storage of its own.  Handing one to a callee
    // therefore used to take `f2c_arg`'s fallback overload — `&val`, the
    // address of the generator OBJECT — and the callee read an `int`, an
    // `int` and a lambda as if they were the array.  Measured:
    //
    //     R = FSUM( N, SQRT( SX ) )      gfortran 10.0000 | generated 0.0000
    //
    // A compile error would have been the better failure; it was SILENT.
    //
    // `data()` materializes on first use and returns the buffer.
    // `f2c_has_data_ptr` looks for exactly this (a member `data()` returning
    // a pointer), so `f2c_arg` then takes its data-pointer overload for an
    // implied-DO just as it does for `f2c::arr` — the generator's own storage
    // now crosses the ABI instead of the generator.  The buffer lives in the
    // object, and the relevant object is a temporary in the full-expression
    // that contains the call, so the callee sees valid storage for exactly as
    // long as Fortran allows it to read (same lifetime argument as the
    // scalar `&val` overload).
    //
    // Disabled for a NESTED expansion (a func that returns another
    // implied_do): its leaves are the INNER generator's values, so one buffer
    // entry per outer iteration would be the wrong shape.  Such a call keeps
    // the previous `&val` behaviour rather than silently inventing a layout
    // (the SFINAE below makes `f2c_has_data_ptr` false for it).
    using value_type = std::decay_t<decltype(std::declval<const Func&>()(0))>;
    // What the walk actually visits: an array-valued ac-value contributes its
    // ELEMENTS (``visit_implied_value``), so the materialized array has the
    // leaf type — the same type ``to_array`` below builds.
    using leaf_type = implied_leaf_t<value_type>;

    template<typename V = value_type,
             std::enable_if_t<!is_implied_do<std::decay_t<V>>::value, int> = 0>
    leaf_type* data() const {
        if (!_materialized) {
            _buf.clear();
            if constexpr (!is_ac_array_value<value_type>::value
                          && !is_tuple<value_type>::value) {
                if (step > 0 && start <= end) {
                    _buf.reserve(static_cast<std::size_t>((end - start) / step + 1));
                } else if (step < 0 && start >= end) {
                    _buf.reserve(static_cast<std::size_t>((start - end) / (-step) + 1));
                }
            }
            for_each([&](auto&& v) {
                _buf.push_back(static_cast<leaf_type>(v));
            });
            _materialized = true;
        }
        return _buf.data();
    }

    // ── Element COUNT of the same materialization ─────────────────
    //
    // The rest of the runtime keys its rank-1 array intrinsics on ONE shape
    // — ``data()`` + ``capacity()`` (``array_like_rank1`` in
    // array_intrinsics_v2.h) — because an implied-DO in an array
    // constructor IS an array value (F2018 R769/R771): ``SUM([(i, i=1,n)])``
    // and ``SUM(a)`` are the same reduction over the same elements.  The
    // generator had ``data()`` but not ``capacity()``, so every such
    // reduction failed to compile:
    //
    //   error: no matching function for call to 'sum(f2c::implied_do<...>)'
    //   note: 'const f2c::implied_do<...>' has no member named 'capacity'
    //
    // Same SFINAE gate as ``data()``: a NESTED expansion's leaves are the
    // inner generator's values, so its buffer would have one entry per outer
    // iteration — the wrong shape, and the count would be that of the wrong
    // array.  Asking for the count materializes, exactly as ``data()`` does,
    // because the count is not known before the walk.
    template<typename V = value_type,
             std::enable_if_t<!is_implied_do<std::decay_t<V>>::value, int> = 0>
    int capacity() const {
        data();
        return static_cast<int>(_buf.size());
    }

    // ``extent`` — the third accessor the shared rank-1 array surface reads
    // (``f2c::size(a, dim)`` asks ``extent(0)``, while ``size`` (a)`` asks
    // ``capacity()``).  A generator IS a rank-1 array value
    // (F2018 R769/R771), so both spellings of its length must answer the
    // same number; without this one of them had no candidate at all
    // (measured: ``size((/ ((/ ... /), i = 1, n) /))``).
    template<typename V = value_type,
             std::enable_if_t<!is_implied_do<std::decay_t<V>>::value, int> = 0>
    int extent(int d) const {
        return d == 0 ? capacity() : 0;
    }
    template<typename V = value_type,
             std::enable_if_t<!is_implied_do<std::decay_t<V>>::value, int> = 0>
    int lbound(int = 0) const { return 1; }

    // ``flat_elem`` — the ELEMENT accessor every container here carries, and
    // the one the whole-array writers walk (``write_substr_all``'s
    // ``_ws_has_flat`` gate asks for exactly this signature).  A generator
    // IS an array value (F2018 R769/R771), so a statement that assigns one
    // element by element must reach it through the same accessor it uses for
    // a container: without this the gate answered "not an array" and the
    // writer tried to pass the whole GENERATOR as one CHARACTER value, which
    // has no ``write_substr`` (measured: gap_dg_deferred_character_8's
    // ``b(:)(i:i) = char(ichar(a(:)(i:i)) + 4)``).  It materializes through
    // ``data()`` (cached), the accessor family above, so the element count
    // and the elements come from ONE materialization.
    template<typename V = value_type,
             std::enable_if_t<!is_implied_do<std::decay_t<V>>::value, int> = 0>
    leaf_type flat_elem(int i) const { return data()[i]; }

    // ── The materialized ARRAY value ──────────────────────────────
    //
    // ``to_arr()`` is the runtime's single array-operand hook (``_has_to_arr``
    // in array_v2.h): every ``operator=``, comparison and element-wise
    // operator that accepts "an array" spells its operand that way.  An
    // implied-DO inside an array constructor is exactly such an operand —
    // ``test(1:6-i) = (/(j, j=i,5)/)`` assigns a generator to a section —
    // so the generator must expose the hook or the assignment has no
    // overload to bind.  Defined out of line below, once ``arr`` and
    // ``to_array`` are complete.
    template<typename V = value_type,
             std::enable_if_t<!is_implied_do<std::decay_t<V>>::value, int> = 0>
    arr<leaf_type, 1> to_arr() const;

private:
    mutable std::vector<leaf_type> _buf;
    mutable bool _materialized = false;

public:

    // Recursively flatten and call visitor for each leaf value.  Walks in the
    // stride's own direction: an implied-DO with a negative step
    // ``(A(I), I=5,1,-1)`` descends from start to end (audit round 12 F8 —
    // previously the ascending-only ``<=`` loop never ran and emitted NOTHING).
    template<typename Visitor>
    void for_each(Visitor&& visit) const {
        if (step == 0) return;
        if (step > 0) {
            for (T _i = start; _i <= end; _i += step) {
                decltype(auto) val = func(_i);
                visit_implied_value(val, visit);
            }
        } else {
            for (T _i = start; _i >= end; _i += step) {
                decltype(auto) val = func(_i);
                visit_implied_value(val, visit);
            }
        }
    }
};

// ── The LEAF type of a (possibly nested) generator ────────────
//
// A nested implied-DO is one CONCATENATED sequence, not an array of arrays
// (F2018 R771: an ac-value-list is flattened in the order written), and
// ``for_each`` already walks it that way.  Its ``value_type``, however, is
// the type the OUTER lambda returns — for a nested expansion that is the
// INNER generator itself, so materializing on ``value_type`` produced an
// array OF GENERATORS and every comparison against a plain array had no
// candidate:
//
//   error: no match for 'operator!=' (operand types are
//     'f2c::arr<f2c::implied_do<lambda, int>, 1>' and 'f2c::arr<int, 1>')
//
// The element type every consumer needs is what the walk actually visits,
// which is what this trait answers: recurse through a generator's value type
// and a tuple's first element, stop at anything else.  It is the type-side
// twin of ``visit_implied_value``, so the shape of the traversal and the
// type it produces cannot disagree.
template<typename T>
struct implied_leaf<T, std::enable_if_t<is_implied_do<std::decay_t<T>>::value>> {
    using type = typename implied_leaf<
        typename std::decay_t<T>::value_type>::type;
};

// An ARRAY-VALUED ac-value flattens the same way (``visit_implied_value``
// walks its elements), so its leaf is its ELEMENT type.
template<typename T>
struct implied_leaf<T, std::enable_if_t<
    !is_implied_do<std::decay_t<T>>::value
    && is_ac_array_value<std::decay_t<T>>::value>> {
    using type = typename implied_leaf<
        typename std::decay_t<T>::value_type>::type;
};

template<typename... Ts>
struct implied_leaf<std::tuple<Ts...>> {
    using type = typename implied_leaf<
        std::tuple_element_t<0, std::tuple<Ts...>>>::type;
};

// ── Helper to deduce template args ─────────────────────────────
//
// A loop BOUND may arrive as a reference wrapper rather than a plain value:
// a COMMON-block member is a ``common_ref<T>``, so ``(i, i = n1, n2)`` with
// ``COMMON /C/ N1, N2`` passes two ``common_ref<int>`` values.  The
// control variable is an ordinary scalar (F2018 19.5.3.2 — an implied-DO's
// control is the loop variable's own type), so the deduction must look
// THROUGH the wrapper: ``std::common_type_t`` answers the wrapper itself,
// and constructing it from a bare ``int`` has no matching constructor.
//
// ``implied_leaf``/``value_type`` is not the right answer either — for an
// array-valued bound it names the ELEMENT, which is a different question
// from "what scalar type is this bound".  So this states its own unwrap:
// anything with a ``value_type`` that is not itself (a reference wrapper)
// is reduced to it, and a plain scalar is returned unchanged.
template<typename T, typename = void>
struct ido_scalar { using type = std::decay_t<T>; };

template<typename T>
struct ido_scalar<T, std::void_t<typename std::decay_t<T>::value_type>> {
    using type = typename std::decay_t<T>::value_type;
};

template<typename T>
using ido_scalar_t = typename ido_scalar<T>::type;

template<typename S, typename E, typename Func>
inline implied_do<Func, std::common_type_t<ido_scalar_t<S>, ido_scalar_t<E>>>
ido(S start, E end, Func func) {
    using T = std::common_type_t<ido_scalar_t<S>, ido_scalar_t<E>>;
    return implied_do<Func, T>(T(start), T(end), T(1), func);
}

template<typename S, typename E, typename St, typename Func>
inline implied_do<Func, std::common_type_t<ido_scalar_t<S>, ido_scalar_t<E>,
                                          ido_scalar_t<St>>>
ido(S start, E end, St step, Func func) {
    using T = std::common_type_t<ido_scalar_t<S>, ido_scalar_t<E>,
                                 ido_scalar_t<St>>;
    return implied_do<Func, T>(T(start), T(end), T(step), func);
}

// ── Specialize is_implied_do for implied_do<F, T> ──────────────

template<typename F, typename T> struct is_implied_do<implied_do<F, T>> : std::true_type {};

// ── Implied-DO that modifies external variable ──
// For (i,i=2,3): for(i=2;i<=3;i++) emit the value of i via write chain

template<typename T>
struct implied_do_ref {
    int start, end, step;
    T& var;
    implied_do_ref(int s, int e, int st, T& v) : start(s), end(e), step(st), var(v) {}

    template<typename Visitor>
    void for_each(Visitor&& visit) const {
        if (step == 0) return;
        var = start;
        if (step > 0) {
            for (; var <= end; var += step) {
                visit(var);
            }
        } else {
            for (; var >= end; var += step) {
                visit(var);
            }
        }
    }
};

template<typename T> struct is_implied_do<implied_do_ref<T>> : std::true_type {};

template<typename T>
inline implied_do_ref<T> ido_ref(int start, int end, int step, T& var) {
    return implied_do_ref<T>(start, end, step, var);
}

template<typename T>
inline implied_do_ref<T> ido_ref(int start, int end, T& var) {
    return implied_do_ref<T>(start, end, 1, var);
}

template<typename T> inline constexpr bool is_implied_do_v = is_implied_do<T>::value;

// ── An implied-DO as an ARRAY VALUE ───────────────────────────
//
// An implied-DO inside an array constructor (``(/ (i*i, i=1,n) /)``, F2018
// R771) denotes an ARRAY, and an array-valued ACTUAL argument is associated
// with an array dummy through a temporary (F2018 15.5.5.2).  ``arr`` already
// IS that temporary — it takes an implied-DO through its own
// ``operator=(const implied_do<Func>&)`` — but that is an ASSIGNMENT: it needs
// a destination declared first, which is exactly what a call argument does not
// have.  ``to_array`` is the expression form of the same materialization; its
// DEFINITION lives in fortran_descriptor.h, where ``arr`` is complete, and
// walks the generator through the same ``for_each`` the assignment form uses,
// so the two agree — in particular on the direction a descending
// ``I=5,1,-1`` walks.  Declared here because this header owns the implied-DO
// vocabulary and is visible before ``arr`` exists.
//
// The element type is the generator's LEAF type, not its ``value_type``:
// a nested expansion's value type is the inner generator, while the walk
// flattens to that generator's own elements (see ``implied_leaf``).
// Tuple builder for READ implied-DO bodies: lvalue targets (array elements,
// scalars, substring proxies) stay as T& so READ writes into them, while
// prvalue nested implied-DO generators (f2c::ido(...)) are moved BY VALUE
// instead of binding dangling rvalue references (unlike std::forward_as_tuple).
template<typename... Ts>
inline std::tuple<Ts...> read_tuple(Ts&&... xs) {
    return std::tuple<Ts...>(std::forward<Ts>(xs)...);
}

template<typename Func, typename T>
inline arr<implied_leaf_t<typename implied_do<Func, T>::value_type>, 1>
to_array(const implied_do<Func, T>& ido);

// ── An ac-value-LIST as an ARRAY VALUE ────────────────────────
//
// F2018 R769/R770: an array constructor's ac-value-list is a list of SCALAR
// values and ac-implied-dos, and the array it denotes is those pieces
// CONCATENATED in the order written — ``[3.0, (f(k), k=1,m), 17.0]`` is a
// rank-1 array of ``m + 2`` elements.  A generator is therefore not an
// element of the container and cannot be an entry in a braced list, so the
// list is WALKED instead: ``visit_implied_value`` above is the runtime's one
// authority for "a scalar or an implied-DO, nested included" (the helper the
// I/O list already uses), and it visits exactly the pieces a constructor
// writes.  Declared here for the same reason ``to_array(implied_do)`` is —
// ``arr`` is still incomplete in this header; the body lives in
// fortran_descriptor.h, where ``arr`` is complete.
//
// The element type is a TEMPLATE ARGUMENT rather than deduced: a list of
// generators has no scalar piece to deduce it from.  That is also why this is
// not an overload of ``to_array``: an explicit ``<T>`` there would bind
// ``to_array``'s own FIRST template parameter (the generator's callable).
template <typename T, typename... Pieces>
inline arr<T, 1> ac_values(const std::tuple<Pieces...>& pieces);

// The same materialization for a constructor that STATES its CHARACTER
// length (F2018 R770 ``[character(len=n) :: ...]``).  The stated type
// parameters govern every ac-value — each is converted to the declared type
// and length ([7.4.4.2]: the values are converted, padding or truncating as
// CHARACTER assignment does) — so the width is an INPUT here, never the
// maximum the ac-values happen to have.
template <typename T, typename... Pieces>
inline arr<T, 1> ac_values_len(std::ptrdiff_t len,
                               const std::tuple<Pieces...>& pieces);

// The member form of the same materialization, so a generator satisfies the
// ``_has_to_arr`` array-operand hook every runtime assignment/comparison is
// written against.  Out of line because ``arr`` is incomplete in the class
// body; the body only needs the DECLARATION above, and is instantiated on
// first use, by which time fortran_descriptor.h has defined ``to_array``.
template<typename Func, typename T>
template<typename V, std::enable_if_t<!is_implied_do<std::decay_t<V>>::value,
                                      int>>
arr<typename implied_do<Func, T>::leaf_type, 1>
implied_do<Func, T>::to_arr() const {
    return f2c::to_array(*this);
}

} // namespace f2c
