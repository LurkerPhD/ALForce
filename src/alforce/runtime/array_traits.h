#pragma once
// ═══════════════════════════════════════════════════════════════
// alforce runtime — Non-intrusive array protocol registry (Phase 1a)
//
// Why this header exists:
//   The runtime preserves distinct storage layouts where ABI or
//   -fno-strict-aliasing performance requires them (farrs, farrs_view,
//   arr, fortran_array, poly_array, fstrs_view), without inheriting any
//   CRTP base class (avoiding C++17 standard-layout / aggregate-init
//   risks).  Instead, every array, view, section proxy, and lazy
//   expression opts in via a single closed specialization of
//   ``f2c::array_traits<A>`` (never duck-typed by member sniffing).
//
//   Contract when ``is_array == true``:
//     value_type             semantic element type (e.g. fstring_dyn
//                            for fstrs_view and packed character arrays)
//     static_parent_rank     compile-time parent/storage rank, or
//                            ``dynamic_rank`` (-1) when erased/runtime
//     static_result_rank     compile-time result rank (distinct from
//                            parent rank for slices!), or ``dynamic_rank``
//     is_contiguous_static   true only when dense column-major at
//                            compile time
//     has_data               true only when ``data(a)`` yields a
//                            value_type* matching the logical elements
//     is_writable            true when logical elements may be written
//     is_section             true for section/slice/part_ref views
//     is_lazy_expr           true for _ew_* expression nodes
//
//     runtime_rank(a)        actual runtime result rank (int)
//     size(a)                logical element count (std::size_t; never
//                            CHARACTER length)
//     extent(a, d)           0-based result dimension extent (ptrdiff_t)
//     lbound(a, d)           0-based result dimension lower bound
//     runtime_contiguous(a)  true iff logical elements are dense in
//                            column-major order at runtime
//     flat_elem(a, i)        0-based column-major element read
//
//   Phase 1a is strictly read-only registration side-by-side with the
//   existing predicates, operators, and intrinsics.
// ═══════════════════════════════════════════════════════════════

#include <cstddef>
#include <type_traits>

namespace f2c {

// Sentinel distinguishing a compile-time-unknown/runtime rank from scalar 0
// and valid Fortran array ranks 1..15.
inline constexpr int dynamic_rank = -1;

// Governs how ``f2c::value_of<Rank>(v)`` adapts an array operand at a call
// site that knows the Fortran rank:
//   borrow_or_copy       — preserve backing storage/strides for non-owning
//                          views (or move/copy owning arrays via unranked
//                          ``value_of``).
//   materialize_own_rank — materialize via ``to_arr()`` (already preserves rank).
//   materialize_at_rank  — materialize via ``to_arr_ranked<Rank>()`` so lazy
//                          trees and sections do not flatten to rank 1.
enum class array_value_policy {
    borrow_or_copy,
    materialize_own_rank,
    materialize_at_rank,
};

// Forward declaration for non-aliasing owning snapshots returned by
// ``copy_owned_flat`` (defined in array_v2.h).
template<typename T, int N> struct arr;

// Primary template: NOT an f2c array (closed opt-in registry).
template<typename A, typename Enable = void>
struct array_traits {
    static constexpr bool is_array = false;
};

// Nested-proxy adapter: C++ cannot deduce template arguments from a nested
// class like ``arr<T, N>::row_proxy``, so nested proxies declare an inner
// ``_f2c_nested_array_traits`` type that this specialization forwards to.
template<typename A>
struct array_traits<A, std::void_t<typename A::_f2c_nested_array_traits>>
    : A::_f2c_nested_array_traits {};

template<typename A, typename = void>
struct _f2c_value_policy_helper {
    static constexpr array_value_policy value = array_value_policy::borrow_or_copy;
};
template<typename A>
struct _f2c_value_policy_helper<
    A, std::void_t<decltype(array_traits<A>::value_policy)>> {
    static constexpr array_value_policy value = array_traits<A>::value_policy;
};
template<typename A>
inline constexpr array_value_policy f2c_value_policy_v =
    _f2c_value_policy_helper<std::decay_t<A>>::value;

// Convenience query traits (decay only for type lookup; never strip const
// from actual element-read/write signatures).
template<typename A>
inline constexpr bool is_f2c_array_v = array_traits<std::decay_t<A>>::is_array;

template<typename A, bool = is_f2c_array_v<A>>
struct _f2c_elem_helper {
    using type = void;
};
template<typename A>
struct _f2c_elem_helper<A, true> {
    using type = typename array_traits<std::decay_t<A>>::value_type;
};
template<typename A>
using f2c_elem_t = typename _f2c_elem_helper<A>::type;

template<typename A, bool = is_f2c_array_v<A>>
struct _f2c_rank_helper {
    static constexpr int parent = dynamic_rank;
    static constexpr int result = dynamic_rank;
    static constexpr bool writable = false;
    static constexpr bool contiguous_static = false;
    static constexpr bool has_data = false;
    static constexpr bool section = false;
    static constexpr bool lazy_expr = false;
};
template<typename A>
struct _f2c_rank_helper<A, true> {
    using T_ = array_traits<std::decay_t<A>>;
    static constexpr int parent = T_::static_parent_rank;
    static constexpr int result = T_::static_result_rank;
    static constexpr bool writable = T_::is_writable;
    static constexpr bool contiguous_static = T_::is_contiguous_static;
    static constexpr bool has_data = T_::has_data;
    static constexpr bool section = T_::is_section;
    static constexpr bool lazy_expr = T_::is_lazy_expr;
};

template<typename A>
inline constexpr int f2c_parent_rank_v = _f2c_rank_helper<A>::parent;

template<typename A>
inline constexpr int f2c_result_rank_v = _f2c_rank_helper<A>::result;

template<typename A>
inline constexpr bool is_f2c_writable_v = _f2c_rank_helper<A>::writable;

template<typename A>
inline constexpr bool is_f2c_contiguous_static_v = _f2c_rank_helper<A>::contiguous_static;

template<typename A>
inline constexpr bool is_f2c_has_data_v = _f2c_rank_helper<A>::has_data;

template<typename A>
inline constexpr bool is_f2c_section_v = _f2c_rank_helper<A>::section;

template<typename A>
inline constexpr bool is_f2c_lazy_expr_v = _f2c_rank_helper<A>::lazy_expr;

// Classification of how a scalar CHARACTER representation determines its length.
enum class char_length_kind {
    none = 0,
    compile_time,   // fstring<N>, char
    runtime_fixed,  // fstring_view, fstring_dyn, substr_proxy<S>
    deferred_alloc, // fortran_char, char_component_ref
    external_c,     // const char*, char* (NUL-terminated)
    external_cpp,   // std::string
};

// Strip reference and top-level cv-qualifiers WITHOUT array-to-pointer decay
// (C++20 std::remove_cvref_t), so ``const char (&)[N]`` keeps its array bound
// ``char[N]`` when querying ``char_scalar_traits<T>``.
template<typename T>
using remove_cvref_t = std::remove_cv_t<std::remove_reference_t<T>>;

// Closed opt-in capability registry for scalar CHARACTER representations.
// Array representations (e.g. fstrs_view) remain solely in array_traits<A>.
// Specializations live in fortran_string.h where all string types are visible.
template<typename T>
struct char_scalar_traits {
    static constexpr bool is_char_scalar = false;
    static constexpr bool is_f2c_char = false;
    static constexpr bool is_writable = false;
    static constexpr bool is_aliased = false;
    static constexpr bool is_abi_scalar = false;
    static constexpr char_length_kind length_kind = char_length_kind::none;
    static constexpr std::size_t static_len = 0;
};

template<typename T>
inline constexpr bool is_char_scalar_v =
    char_scalar_traits<remove_cvref_t<T>>::is_char_scalar;

// Closed marker for F2C runtime CHARACTER scalar types (fstring<N>,
// fstring_view, fstring_dyn, substr_proxy<S>, fortran_char,
// char_component_ref, _fstr_concat, and scalar_ptr/common_ref wrapping them).
// Single source of truth shared by is_fstring_like, byte-size inquiries, and
// unified operators.
template<typename T>
struct is_f2c_char_scalar
    : std::bool_constant<char_scalar_traits<remove_cvref_t<T>>::is_f2c_char> {};

template<typename T>
inline constexpr bool is_f2c_char_scalar_v =
    is_f2c_char_scalar<T>::value;

template<typename T>
inline constexpr bool is_char_writable_v =
    char_scalar_traits<remove_cvref_t<T>>::is_writable;

template<typename T>
inline constexpr bool is_char_aliased_v =
    char_scalar_traits<remove_cvref_t<T>>::is_aliased;

template<typename T>
inline constexpr bool is_char_abi_scalar_v =
    char_scalar_traits<remove_cvref_t<T>>::is_abi_scalar;

template<typename A, typename B>
inline constexpr bool is_f2c_char_binary_op_v =
    is_char_scalar_v<A> && is_char_scalar_v<B>
    && (is_f2c_char_scalar_v<A> || is_f2c_char_scalar_v<B>);

// ── Fortran numeric type promotion (F2018 10.1.5.2.1 Table 10.2) ──
// Never delegates narrow integer pairs to std::common_type (which widens
// int8_t + int16_t to 4-byte int via C++ integral promotion, violating
// Fortran kind(1_1 + 1_2) == 2 — E3).  Exact rules verified against gfortran:
//   - Same type T, T          -> T (no integral promotion)
//   - Int(k1)  op Int(k2)     -> Int(max(k1, k2))
//   - Real(k1) op Int(k2)     -> Real(k1)  (e.g. r4 + i8 -> r4)
//   - Real(k1) op Real(k2)    -> Real(max(k1, k2))
//   - Cmplx(k) op Int(*)      -> Cmplx(k)
//   - Cmplx(k) op Real(r)     -> Cmplx(max(k, r))  (e.g. c8 + r8 -> c16)
//   - Cmplx(k) op Cmplx(m)    -> Cmplx(max(k, m))
namespace detail {

template<typename T>
inline constexpr bool _is_fortran_complex_v =
    std::is_same_v<std::decay_t<T>, f2c_c8>
    || std::is_same_v<std::decay_t<T>, f2c_c16>;

template<typename T>
inline constexpr bool _is_fortran_int_v =
    std::is_integral_v<std::decay_t<T>>
    && !std::is_same_v<std::decay_t<T>, bool>;

template<typename T>
inline constexpr bool _is_fortran_numeric_v =
    _is_fortran_int_v<T>
    || std::is_floating_point_v<std::decay_t<T>>
    || _is_fortran_complex_v<T>;

template<typename A, typename B, typename Enable = void>
struct _fortran_common_type_impl {};

template<typename T>
struct _fortran_common_type_impl<
    T, T, std::enable_if_t<_is_fortran_numeric_v<T> || std::is_same_v<T, bool>>> {
    using type = T;
};

template<typename A, typename B>
struct _fortran_common_type_impl<
    A, B,
    std::enable_if_t<!std::is_same_v<A, B>
                     && _is_fortran_numeric_v<A>
                     && _is_fortran_numeric_v<B>>> {
private:
    static auto _deduce() {
        if constexpr (_is_fortran_complex_v<A> || _is_fortran_complex_v<B>) {
            if constexpr (std::is_same_v<A, f2c_c16> || std::is_same_v<B, f2c_c16>
                          || (std::is_floating_point_v<A> && sizeof(A) >= sizeof(f2c_r8))
                          || (std::is_floating_point_v<B> && sizeof(B) >= sizeof(f2c_r8))) {
                return f2c_c16{};
            } else {
                return f2c_c8{};
            }
        } else if constexpr (std::is_floating_point_v<A> && std::is_floating_point_v<B>) {
            if constexpr (sizeof(A) > sizeof(B)) return A{};
            else if constexpr (sizeof(B) > sizeof(A)) return B{};
            else return std::common_type_t<A, B>{};
        } else if constexpr (std::is_floating_point_v<A>) {
            return A{};
        } else if constexpr (std::is_floating_point_v<B>) {
            return B{};
        } else {
            // Both are non-bool integers: keep wider kind without widening to int.
            if constexpr (std::is_signed_v<A> == std::is_signed_v<B>) {
                if constexpr (sizeof(A) > sizeof(B)) return A{};
                else if constexpr (sizeof(B) > sizeof(A)) return B{};
                else if constexpr (sizeof(A) < sizeof(int)) return A{};
                else return std::common_type_t<A, B>{};
            } else {
                return std::common_type_t<A, B>{};
            }
        }
    }
public:
    using type = decltype(_deduce());
};

// C++ bool + arithmetic fallback (for legacy arr<bool, N> helpers if any).
template<typename A, typename B>
struct _fortran_common_type_impl<
    A, B,
    std::enable_if_t<!std::is_same_v<A, B>
                     && ((std::is_same_v<A, bool> && std::is_arithmetic_v<B>)
                         || (std::is_same_v<B, bool> && std::is_arithmetic_v<A>))>> {
    using type = std::common_type_t<A, B>;
};

}  // namespace detail

template<typename A, typename B>
struct fortran_common_type
    : detail::_fortran_common_type_impl<std::decay_t<A>, std::decay_t<B>> {};

template<typename A, typename B>
using fortran_common_type_t = typename fortran_common_type<A, B>::type;

template<typename A, typename B, typename = void>
struct has_fortran_common_type : std::false_type {};
template<typename A, typename B>
struct has_fortran_common_type<A, B, std::void_t<fortran_common_type_t<A, B>>>
    : std::true_type {};
template<typename A, typename B>
inline constexpr bool has_fortran_common_type_v =
    has_fortran_common_type<A, B>::value;

}  // namespace f2c
