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

// ── Trait to detect implied_do (must be before implied_do) ────

template<typename T> struct is_implied_do : std::false_type {};
template<typename T> struct is_tuple : std::false_type {};
template<typename... Ts> struct is_tuple<std::tuple<Ts...>> : std::true_type {};

template<typename T, typename Visitor>
inline void visit_implied_value(T&& val, Visitor&& visit) {
    using value_t = std::decay_t<T>;
    if constexpr (is_implied_do<value_t>::value) {
        val.for_each(std::forward<Visitor>(visit));
    } else if constexpr (is_tuple<value_t>::value) {
        std::apply([&](auto&&... elems) {
            (visit_implied_value(std::forward<decltype(elems)>(elems), visit), ...);
        }, std::forward<T>(val));
    } else {
        visit(std::forward<T>(val));
    }
}

// ── Implied-DO range ───────────────────────────────────────────
// Wraps a callable that produces values for each iteration

template<typename Func>
struct implied_do {
    int start, end, step;
    Func func;

    implied_do(int s, int e, int st, Func f)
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

    template<typename V = value_type,
             std::enable_if_t<!is_implied_do<std::decay_t<V>>::value, int> = 0>
    value_type* data() const {
        if (!_materialized) {
            _buf.clear();
            for_each([&](auto&& v) {
                _buf.push_back(static_cast<value_type>(v));
            });
            _materialized = true;
        }
        return _buf.data();
    }

private:
    mutable std::vector<value_type> _buf;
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
            for (int _i = start; _i <= end; _i += step) {
                decltype(auto) val = func(_i);
                visit_implied_value(val, visit);
            }
        } else {
            for (int _i = start; _i >= end; _i += step) {
                decltype(auto) val = func(_i);
                visit_implied_value(val, visit);
            }
        }
    }
};

// ── Helper to deduce template args ─────────────────────────────

template<typename Func>
inline implied_do<Func> ido(int start, int end, Func func) {
    return implied_do<Func>(start, end, 1, func);
}

template<typename Func>
inline implied_do<Func> ido(int start, int end, int step, Func func) {
    return implied_do<Func>(start, end, step, func);
}

// ── Specialize is_implied_do for implied_do<F> ──────────────────

template<typename F> struct is_implied_do<implied_do<F>> : std::true_type {};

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
template<typename T, int N> struct arr;

template<typename Func>
inline arr<typename implied_do<Func>::value_type, 1>
to_array(const implied_do<Func>& ido);

} // namespace f2c
