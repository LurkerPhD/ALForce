#pragma once
// ═══════════════════════════════════════════════════════════════
//  f2c::array — the ONE array name generated code declares.
//
// Why this file exists: the runtime has four array implementations, and
// each exists for a measured reason — they are NOT redundant.
//
//   arr<T, N>              runtime extents (owning or non-owning view);
//                          the shape is not known until the program runs.
//   farrs<T, E..., L...>   compile-time extents, INLINE storage (no malloc).
//   farrs_view<T, E..., L...>
//                          compile-time extents, non-owning view.  Both of
//                          these fold the element offset to a constant, which
//                          is what makes ``A(i, j)`` cost the same as a
//                          hand-written flat index (measured 0.42ms vs 4.8ms
//                          for the runtime-extent form — see
//                          tests/perf/perf_gauss2_complex.f).
//   fortran_array<T, N>    the byte-exact native-Fortran DESCRIPTOR mirror,
//                          required whenever a converted unit and a native
//                          one share a symbol (see fortran_descriptor.h's
//                          own note on why its implementation must NOT be
//                          merged with arr's).
//
// A translation unit could see any of them, so the DECLARATION surface used
// to leak all four names into code that only ever writes ``A(i, j)``.  The
// reading of that code should not require knowing which storage the
// transpiler picked, so every declaration now names ``f2c::array``:
//
//   f2c::array<f2c_r8, 2>                     runtime extents   → arr
//   f2c::array<f2c_r8, 2, f2c::abi>           descriptor mirror → fortran_array
//   f2c::array<f2c_r8, 3, f2c::ext<6,48,4,1,1,1>>
//                                             static extents    → farrs_view
//   f2c::array<f2c_r8, 3, f2c::ext<6,48,4,1,1,1>, f2c::own>
//                                             static + storage  → farrs
//
// WHICH implementation a line gets is a compile-time fact the transpiler
// already knows, and it stays its decision — the name carries the shape the
// same way ``f2c::ext<6,48,4,1,1,1>`` spells it out for a reader.
//
// This is an alias TEMPLATE, not a wrapper class: ``f2c::array<T,N>`` IS
// ``arr<T,N>`` (asserted below), so there is no wrapper object, no extra
// member, and no indirection.  That matters — a member besides the data
// pointer is exactly what stops g++ folding the offset under the build's
// required ``-fno-strict-aliasing`` (measured 2.2-6.3x).
// ═══════════════════════════════════════════════════════════════

// ═══════════════════════════════════════════════════════════════
// REQUIRES the four implementation headers to be visible already:
// this file is included from common.h AFTER fortran_descriptor.h (which
// pulls in array_v2.h, where arr / farrs / farrs_view live).
// ═══════════════════════════════════════════════════════════════

#include <type_traits>

namespace f2c {

// ── Shape/kind markers, one per non-default family ──────────────
//
// ``abi`` marks the native-descriptor mirror.  Its layout is a
// cross-compiler contract (a native Fortran object defines the same
// symbol), so it can never be selected by inference from the extent
// list: the marker says the bytes are not ours to choose.
struct abi {};
// ``own`` marks static extents WITH inline storage.  Without it, a
// static-extent array is the non-owning view — the common case, since a
// dummy argument never owns its storage.
struct own {};

// ``ext`` carries a compile-time extents-then-lower-bounds list, one
// entry per dimension each.  Spelled as a nested marker rather than a flat
// int pack so it can sit beside ``abi``/``own`` (a template parameter list
// cannot mix a type pack with a non-type pack), and so the shape reads as
// one group: ``ext<6,48,4,1,1,1>`` is 6x48x4 with all lower bounds 1.
template<int... V>
struct ext {
    static_assert(sizeof...(V) % 2 == 0,
                  "f2c::ext needs E0..En-1 followed by L0..Ln-1");
    static constexpr int rank = (int)sizeof...(V) / 2;
};

// ── The dispatch ────────────────────────────────────────────────
template<typename T, int N = 1, typename... Spec>
struct array_of { using type = arr<T, N>; };

template<typename T, int N>
struct array_of<T, N, abi> { using type = fortran_array<T, N>; };

template<typename T, int N, int... V>
struct array_of<T, N, ext<V...>> {
    static_assert(ext<V...>::rank == N,
                  "f2c::array: f2c::ext rank must match the rank argument");
    using type = farrs_view<T, V...>;
};

template<typename T, int N, int... V>
struct array_of<T, N, ext<V...>, own> {
    static_assert(ext<V...>::rank == N,
                  "f2c::array: f2c::ext rank must match the rank argument");
    using type = farrs<T, V...>;
};

template<typename T, int N = 1, typename... Spec>
using array = typename array_of<T, N, Spec...>::type;

// The alias must BE the implementation class, never a wrapper around it:
// these assert the identity the whole design rests on.
static_assert(std::is_same_v<array<double, 2>, arr<double, 2>>,
              "f2c::array<T,N> must alias arr<T,N> exactly");
static_assert(std::is_same_v<array<double, 2, abi>, fortran_array<double, 2>>,
              "f2c::array<T,N,abi> must alias fortran_array<T,N> exactly");
static_assert(std::is_same_v<array<double, 3, ext<6, 48, 4, 1, 1, 1>>,
                             farrs_view<double, 6, 48, 4, 1, 1, 1>>,
              "f2c::array<T,N,ext<..>> must alias farrs_view exactly");
static_assert(std::is_same_v<array<double, 3, ext<6, 48, 4, 1, 1, 1>, own>,
                             farrs<double, 6, 48, 4, 1, 1, 1>>,
              "f2c::array<T,N,ext<..>,own> must alias farrs exactly");
// No wrapper: the aliased type has the implementation's own size.
static_assert(sizeof(array<double, 2>) == sizeof(arr<double, 2>),
              "f2c::array must not add storage");

// Reinterpret a storage-associated base as a rank-R array<T, R> view at optional byte_off.
template<typename T, int R, typename Base>
inline array<T, R> alias_arr(Base&& base, std::array<int, R> dims) noexcept {
    return array<T, R>(reinterpret_cast<T*>(detail::alias_ptr_impl(base, 0)), dims);
}

template<typename T, int R, typename Base>
inline array<T, R> alias_arr(Base&& base, std::array<int, R> dims, std::array<int, R> lbs) noexcept {
    return array<T, R>(reinterpret_cast<T*>(detail::alias_ptr_impl(base, 0)), dims, lbs);
}

template<typename T, int R, typename Base>
inline array<T, R> alias_arr(Base&& base, std::ptrdiff_t byte_off, std::array<int, R> dims) noexcept {
    return array<T, R>(reinterpret_cast<T*>(detail::alias_ptr_impl(base, 0) + byte_off), dims);
}

template<typename T, int R, typename Base>
inline array<T, R> alias_arr(Base&& base, std::ptrdiff_t byte_off, std::array<int, R> dims,
                             std::array<int, R> lbs) noexcept {
    return array<T, R>(reinterpret_cast<T*>(detail::alias_ptr_impl(base, 0) + byte_off), dims, lbs);
}

// Dummy-argument array bindings.  ``view`` rebinds the caller's storage (the
// Fortran ``void*`` slot) as a non-owning rank-sized array: the element type is
// spelled once and the rank is the number of extents.  Extents may be any
// integer width (-i8 builds pass f2c_i8); they are narrowed here, once.
template<typename T, typename... Dims>
inline array<T, static_cast<int>(sizeof...(Dims))> view(void* p, Dims... dims) {
    return array<T, static_cast<int>(sizeof...(Dims))>(
        static_cast<T*>(p),
        std::array<int, sizeof...(Dims)>{static_cast<int>(dims)...});
}

// ``dims(a, b, ...)`` builds the std::array<int, N> a bound list needs, with the
// same narrowing from any integer width.
template<typename... Ds>
inline std::array<int, sizeof...(Ds)> dims(Ds... ds) {
    return std::array<int, sizeof...(Ds)>{static_cast<int>(ds)...};
}

// The same view over a non-1 lower bound.
template<typename T, std::size_t N>
inline array<T, static_cast<int>(N)> view_lb(void* p, std::array<int, N> extents, std::array<int, N> lbs) {
    return array<T, static_cast<int>(N)>(static_cast<T*>(p), extents, lbs);
}

}  // namespace f2c
