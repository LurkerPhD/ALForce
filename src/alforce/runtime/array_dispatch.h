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
// ``alloc`` marks a native-descriptor mirror for a Fortran ALLOCATABLE
// array (F2018 8.5.7 guarantees contiguity: dim-0 stride == 1 and
// span == sizeof(T) for arithmetic elements).  Layout-identical to ``abi``.
struct alloc {};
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

template<typename T, int N>
struct array_of<T, N, alloc> { using type = fortran_array_alloc<T, N>; };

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
static_assert(std::is_same_v<array<double, 2, alloc>, fortran_array_alloc<double, 2>>,
              "f2c::array<T,N,alloc> must alias fortran_array_alloc<T,N> exactly");
static_assert(sizeof(array<double, 4, alloc>) == sizeof(array<double, 4, abi>)
              && alignof(array<double, 4, alloc>) == alignof(array<double, 4, abi>)
              && std::is_standard_layout_v<array<double, 4, alloc>>,
              "f2c::array<T,N,alloc> must stay ABI-identical to f2c::array<T,N,abi>");
static_assert(std::is_same_v<array<double, 3, ext<6, 48, 4, 1, 1, 1>>,
                             farrs_view<double, 6, 48, 4, 1, 1, 1>>,
              "f2c::array<T,N,ext<..>> must alias farrs_view exactly");
static_assert(std::is_same_v<array<double, 3, ext<6, 48, 4, 1, 1, 1>, own>,
                             farrs<double, 6, 48, 4, 1, 1, 1>>,
              "f2c::array<T,N,ext<..>,own> must alias farrs exactly");
// No wrapper: the aliased type has the implementation's own size.
static_assert(sizeof(array<double, 2>) == sizeof(arr<double, 2>),
              "f2c::array must not add storage");

// Helper alias: alias_view<T, R> for aliasing-sensitive trivially-copyable
// numeric/logical/complex types, plain array<T, R> for CHARACTER / derived types.
template<typename T, int R>
using alias_array_t = std::conditional_t<_is_alias_memcpy_v<T>, alias_view<T, R>, array<T, R>>;

// Reinterpret a storage-associated base as a rank-R aliasing view at optional byte_off.
template<typename T, int R, typename Base>
inline alias_array_t<T, R> alias_arr(Base&& base, std::array<int, R> dims) noexcept {
    return alias_array_t<T, R>(reinterpret_cast<T*>(detail::alias_ptr_impl(base, 0)), dims);
}

template<typename T, int R, typename Base>
inline alias_array_t<T, R> alias_arr(Base&& base, std::array<int, R> dims, std::array<int, R> lbs) noexcept {
    return alias_array_t<T, R>(reinterpret_cast<T*>(detail::alias_ptr_impl(base, 0)), dims, lbs);
}

template<typename T, int R, typename Base>
inline alias_array_t<T, R> alias_arr(Base&& base, std::ptrdiff_t byte_off, std::array<int, R> dims) noexcept {
    return alias_array_t<T, R>(reinterpret_cast<T*>(detail::alias_ptr_impl(base, 0) + byte_off), dims);
}

template<typename T, int R, typename Base>
inline alias_array_t<T, R> alias_arr(Base&& base, std::ptrdiff_t byte_off, std::array<int, R> dims,
                                     std::array<int, R> lbs) noexcept {
    return alias_array_t<T, R>(reinterpret_cast<T*>(detail::alias_ptr_impl(base, 0) + byte_off), dims, lbs);
}

// Dummy-argument array bindings.  ``view`` rebinds the caller's storage (the
// Fortran ``void*`` slot) as a non-owning strict-aliasing-safe rank-sized view:
// the element type is spelled once and the rank is the number of extents.
// Extents may be any integer width (-i8 builds pass f2c_i8); they are narrowed
// here, once.
template<typename T, typename... Dims>
__attribute__((always_inline)) inline dyn_view<T, static_cast<int>(sizeof...(Dims)), true> view(void* p, Dims... dims) noexcept {
    return dyn_view<T, static_cast<int>(sizeof...(Dims)), true>(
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
__attribute__((always_inline)) inline dyn_view<T, static_cast<int>(N), false> view_lb(void* p, std::array<int, N> extents, std::array<int, N> lbs) noexcept {
    return dyn_view<T, static_cast<int>(N), false>(static_cast<T*>(p), extents, lbs);
}

// ── OpenMP array reductions over class-type arrays ───────────────
//
// Fortran allows an array list item in an OpenMP reduction clause; C/C++
// OpenMP's predefined reduction identifiers accept only scalars and raw
// pointer array sections, while every generated array object (arr, farrs,
// farrs_view, fortran_array) is a class type.  Lowering rewrites such a
// clause into an array-section reduction over a contiguous pack of the
// array's elements (see lowering/bound_omp.py):
//
//   auto& _proto = d;
//   auto _buf = f2c::omp_array_reduction_pack(_proto);   // flat element order
//   auto _ptr = _buf.data();
//   auto _len = static_cast<long long>(_buf.size());
//   #pragma omp parallel for ... shared(_proto, d) reduction(op:_ptr[0:_len])
//   for (...) { auto d = f2c::omp_array_reduction_view(_proto, _ptr); ... }
//   f2c::omp_array_reduction_unpack(d, _buf);
//
// The pack/unpack pair walks the flat element sequence every array
// representation already states (flat_elem(i) / size()), so one body serves
// all four.  `view` rebuilds the original logical shape (extents and lower
// bounds) over the packed buffer, so the body's subscripts name the same
// elements as before; the buffer's column-major layout is the flat order.
// The buffer always allocates at least one value-initialized element: OpenMP
// C/C++ forbids zero-length array sections in reduction clauses, and GCC 15.2
// lowers `reduction(op:p[0:len])` to a do-while loop bounded by `len - 1`,
// which underflows and overwrites the stack when `len == 0` (even if `p` is
// non-null and OMP_NUM_THREADS=1).  `view` keeps `proto`'s original shape and
// `unpack` iterates `a.size()`, so the sentinel slot is never observed when
// `a` is empty.
template<typename A>
inline auto omp_array_reduction_pack(const A& a) {
    using elem_t = std::decay_t<decltype(a.flat_elem(0))>;
    const long long n = static_cast<long long>(a.size());
    std::vector<elem_t> buf(n > 0 ? static_cast<std::size_t>(n) : std::size_t{1});
    for (long long i = 0; i < n; ++i)
        buf[static_cast<std::size_t>(i)] = a.flat_elem(static_cast<int>(i));
    return buf;
}

template<typename A, typename Buf>
inline void omp_array_reduction_unpack(A& a, const Buf& buf) {
    const long long n = static_cast<long long>(a.size());
    for (long long i = 0; i < n; ++i)
        a.flat_elem(static_cast<int>(i)) = buf[static_cast<std::size_t>(i)];
}

template<typename T, int N>
inline arr<T, N> omp_array_reduction_view(const arr<T, N>& proto, T* p) {
    std::array<int, N> dims{}, lbs{};
    for (int k = 0; k < N; ++k) {
        dims[k] = proto.extent(k);
        lbs[k] = proto.lbound(k);
    }
    return arr<T, N>(p, dims, lbs);
}

template<typename T, int... Spec>
inline farrs_view<T, Spec...> omp_array_reduction_view(const farrs_view<T, Spec...>&, T* p) {
    return farrs_view<T, Spec...>(p);
}

template<typename T, int R, bool OneBased>
inline dyn_view<T, R, OneBased> omp_array_reduction_view(const dyn_view<T, R, OneBased>& proto, T* p) {
    if constexpr (OneBased) return dyn_view<T, R, true>(p, proto._dims_array());
    else return dyn_view<T, R, false>(p, proto._dims_array(), proto._lbs_array());
}

template<typename T, int... Spec>
inline farrs_view<T, Spec...> omp_array_reduction_view(const farrs<T, Spec...>&, T* p) {
    return farrs_view<T, Spec...>(p);
}

template<typename T, int Rank>
inline fortran_array<T, Rank> omp_array_reduction_view(const fortran_array<T, Rank>& proto, T* p) {
    static_assert(Rank > 0, "omp_array_reduction_view: rank-erased descriptor");
    ptrdiff_t extents[Rank];
    ptrdiff_t lbs[Rank];
    for (int k = 0; k < Rank; ++k) {
        extents[k] = proto.extent(k);
        lbs[k] = proto.lbound(k);
    }
    return fortran_array<T, Rank>::from_contiguous(p, extents, lbs);
}

// ── OpenMP private allocatable arrays ────────────────────────────
//
// Fortran's OpenMP private clause creates a new list item per implicit
// task.  For an ALLOCATABLE list item that is allocated on entry to the
// region, the new list item is allocated with the SAME bounds (OpenMP
// 5.2 §2.21.3.5 data-sharing attribute rules; the value is undefined);
// when the list item is unallocated on entry, the private copy is
// unallocated as well.
//
// C++ OpenMP implements ``private(x)`` on a class type by
// DEFAULT-constructing it per thread.  A ``fortran_array`` descriptor's
// default construction is the UNALLOCATED state (null data pointer, zero
// bounds), so the per-thread copy lost both the bounds and the storage
// a Fortran body's whole-array assignments write through.
//
// Lowering therefore keeps the private list item and adds a
// ``firstprivate`` helper of this type to the same construct
// (``lowering/bound_omp.py``).  C++ OpenMP COPY-CONSTRUCTS a firstprivate
// class item once per thread and destroys it when the implicit task
// ends: the prototype records only the bounds and allocation state, the
// per-thread copy allocates fresh storage with those bounds, and the
// destructor releases it.  Inside the construct the Fortran name is
// bound to ``get()``.
template<typename T, int Rank>
class omp_private_array {
public:
    omp_private_array() = default;
    // Prototype: snapshots the bounds and allocation state; owns nothing.
    omp_private_array(const fortran_array<T, Rank>& proto) {
        allocated_ = static_cast<bool>(f2c::allocated(proto));
        elem_len_ = static_cast<size_t>(proto.elem_len_bytes());
        if (allocated_ && elem_len_ == 0) elem_len_ = sizeof(T);
        for (int k = 0; k < Rank; ++k) {
            extents_[k] = proto.extent(k);
            lbs_[k] = proto.lbound(k);
        }
    }
    // Per-thread copy: the new private list item.  Allocated with the
    // prototype's bounds (lower bounds included), values undefined; an
    // unallocated prototype leaves the copy unallocated.
    omp_private_array(const omp_private_array& o) {
        allocated_ = o.allocated_;
        elem_len_ = o.elem_len_;
        for (int k = 0; k < Rank; ++k) {
            extents_[k] = o.extents_[k];
            lbs_[k] = o.lbs_[k];
        }
        if (!allocated_) return;
        if (desc_.resize_with_elem(extents_, Rank, elem_len_) != 0) {
            allocated_ = false;
            return;
        }
        for (int k = 0; k < Rank; ++k)
            desc_.set_lbound(k, static_cast<int>(lbs_[k]));
    }
    omp_private_array& operator=(const omp_private_array&) = delete;
    omp_private_array& operator=(omp_private_array&&) = delete;
    ~omp_private_array() {
        // A private copy may also be ALLOCATEd inside the region (an
        // allocatable named private and allocated by the body), so release
        // whatever the descriptor holds at task end; deallocate() is a
        // no-op on an unallocated descriptor.
        desc_.deallocate();
    }
    fortran_array<T, Rank>& get() { return desc_; }
    const fortran_array<T, Rank>& get() const { return desc_; }
private:
    fortran_array<T, Rank> desc_{};
    bool allocated_ = false;
    size_t elem_len_ = 0;
    ptrdiff_t extents_[Rank] = {};
    ptrdiff_t lbs_[Rank] = {};
};

// OpenMP private automatic (runtime-sized explicit-shape) arrays.
// Mirrors ``omp_private_array`` for ``arr<T, Rank>``: the prototype
// snapshots only the shape and lower bounds, each thread's copy allocates
// fresh storage with those exact bounds (values undefined), and the
// destructor releases it when the implicit task ends.
template<typename T, int Rank>
class omp_private_auto_array {
public:
    omp_private_auto_array() = default;
    omp_private_auto_array(const arr<T, Rank>& proto)
        : dims_(proto._dims), lbs_(proto._lb) {}
    omp_private_auto_array(const omp_private_auto_array& o)
        : desc_(o.dims_, o.lbs_), dims_(o.dims_), lbs_(o.lbs_) {}
    omp_private_auto_array& operator=(const omp_private_auto_array&) = delete;
    omp_private_auto_array& operator=(omp_private_auto_array&&) = delete;
    ~omp_private_auto_array() = default;
    arr<T, Rank>& get() { return desc_; }
    const arr<T, Rank>& get() const { return desc_; }
private:
    arr<T, Rank> desc_{};
    std::array<int, Rank> dims_{};
    std::array<int, Rank> lbs_{};
};

}  // namespace f2c
