// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — Unified Array Type (owning + view)
//
// Single type f2c::arr<T, N> with _is_view flag:
//   _view_ptr==nullptr  — owning (Eigen::Matrix backend)
//   _view_ptr!=nullptr  — non-owning view (raw pointer, _lb support)
//
// 1-based Fortran-style () indexing everywhere.
// ═══════════════════════════════════════════════════════════════
#pragma once

#include "runtime/eigen3/Eigen/Dense"
#include <array>
#include <vector>
#include <cstring>
#include <type_traits>
#include <cassert>

namespace f2c {

// ── Range descriptor for array slicing ──
//   arr.slice({1, 5})       → 1D: elements 1..5
//   arr.slice({1, 3}, {2, 4}) → 2D: rows 1..3, cols 2..4
struct range {
    int start;
    int end;
    int step;
    range() : start(1), end(0), step(1) {}             // empty range
    range(int s, int e) : start(s), end(e), step(1) {} // {s, e} via init-list
    range(int s, int e, int st) : start(s), end(e), step(st) {} // {s, e, st} strided
};

template<typename T, int N = 1> struct arr;

// ── Traits: unified array-operand detection for assignment ────
// Any type exposing to_arr() (f2c::arr itself, fortran_array's
// materialization, its slice_view — audit 3.14/3.14a's single
// materialization hook) is an array operand.  The f2c::arr identity
// check keeps the to_arr()-based operator= below from competing with
// the copy / cross-type assignment overloads.
template <typename V, typename = void>
struct _has_to_arr : std::false_type {};
template <typename V>
struct _has_to_arr<V, std::void_t<decltype(std::declval<const V&>().to_arr())>>
    : std::true_type {};

template <typename V> struct _is_arr_type : std::false_type {};
template <typename T, int N> struct _is_arr_type<arr<T, N>> : std::true_type {};

// ── Trait: types compatible with Eigen storage ────────────────
template<typename T>
constexpr bool _is_eigen_type_v = std::is_arithmetic_v<T> ||
    std::is_same_v<T, f2c_c8> || std::is_same_v<T, f2c_c16> ||
    std::is_same_v<T, f2c_l4>;

// ── Helper: compute column-major flat index ───────────────────
namespace detail {
    template<typename Index>
    inline Index flat_index(Index i1, Index d1) { return i1; }
    template<typename Index>
    inline Index flat_index(Index i1, Index d1, Index i2, Index d2) {
        return i2 * d1 + i1;
    }
    template<typename Index>
    inline Index flat_index(Index i1, Index d1, Index i2, Index d2, Index i3, Index d3) {
        return (i3 * d2 + i2) * d1 + i1;
    }
} // namespace detail

// ── Multi-dim slice contiguity (column-major) ──
// A section is a contiguous run of the backing store iff its elements
// in Fortran (column-major) order occupy a consecutive block: the flat
// distance between first and last element equals the element count,
// with all ranges stride-1.  Contiguous sections are returned as a
// non-owning view — Fortran passes a contiguous array section to an
// explicit-shape dummy by reference (no copy), so a write through such
// an actual (e.g. an INTENT(OUT) column slice) must land in the
// caller's storage, never in a temporary that is discarded after the
// call.  Non-contiguous sections (multi-column + partial rows, strided)
// keep the copy — mirroring the compiler pack/unpack of discontiguous
// actuals (flang ArrayRepacking / gfortran -frepack-arrays).
//
// Single authority shared by f2c::arr::slice (its own storage) and
// raw_array_slice (bare C array storage) — the two slice entry points
// must never diverge on what "contiguous" means.  ``R`` is the number of
// sectioned dims (a runtime value for initializer-list based callers).
template<typename S, typename E, typename ST, typename D, typename L>
bool _slice_contiguous(int R, const S& start, const E& end, const ST& step,
                       const D& dims, const L& lb) {
    long long first = 0, last = 0, count = 1, stride = 1;
    for (int k = 0; k < R; ++k) {
        if (step[k] != 1) return false;
        first += (long long)(start[k] - lb[k]) * stride;
        last += (long long)(end[k] - lb[k]) * stride;
        count *= (long long)(end[k] - start[k] + 1);
        stride *= dims[k];
    }
    return count >= 1 && (last - first + 1 == count);
}

// ═══════════════════════════════════════════════════════════════
//  arr<T, N> — unified Fortran array (owning or non-owning view)
//
// Uses Eigen::Matrix for arithmetic element types (optimized
// vector math), std::vector for non-arithmetic types (e.g.
// f2c::fstring<N>) so all arrays use the same arr interface.
// ═══════════════════════════════════════════════════════════════

// ── Local-array initialization policy ──────────────────────────────
// gfortran does NOT zero local arrays: -finit-local-zero is an opt-in
// code-generation flag, and with it off a local array is plain
// uninitialized memory (reading before writing is UB in Fortran too).
// The owning constructors below therefore allocate WITHOUT initializing,
// matching the reference build; `--finit-local-zero` is handled on the
// conversion side, which emits the fill constructor (`declaration =
// assignment`), exactly as gfortran's flag changes its code generation.
// DATA-initializer semantics is defined Fortran behavior and keeps its
// own zero-fill (arr(dims, initializer_list)).
// Measured: the previous unconditional zero-fill (g++ lowered
// resize+setZero to calloc) cost 1.23B instructions/deck vs the Fortran
// reference's 0.18B at identical allocation counts.

template<typename T, int N>
struct arr {
    static constexpr bool _is_arithmetic_elem = _is_eigen_type_v<T>;
    // Use Eigen::Matrix for compatible types (arithmetic + complex + logical),
    // std::vector for others (e.g. f2c::fstring<N>).
    using Storage = std::conditional_t<_is_arithmetic_elem,
        Eigen::Matrix<T, Eigen::Dynamic, 1>,
        std::vector<T>>;

    Storage _data;              // backing storage (Eigen or std::vector)
    T* _view_ptr = nullptr;     // raw pointer (non-null = non-owning view)
    bool _owns = true;          // true = _data owns storage (view rebind sets false)
    T* _p = nullptr;            // unified data pointer: owning->_data.data(),
                                // view->_view_ptr.  operator()/[]/data() use _p
                                // with a branch-free view path (perf: view
                                // loops 2x faster than branching per access).
    std::array<int, N> _dims = {};
    std::array<int, N> _lb = {};

    // ── Constructors ──
    arr() { _lb.fill(1); _p = _data.data(); }
    // Custom copy: default member-wise copy would leave _p pointing at the
    // source's storage.  Rebuild _p from the copied _data / _view_ptr.
    arr(const arr& o) : _data(o._data), _view_ptr(o._view_ptr),
                        _owns(o._owns), _dims(o._dims), _lb(o._lb) {
        _p = _is_view() ? _view_ptr : _data.data();
    }
    arr(arr&& o) noexcept : _data(std::move(o._data)), _view_ptr(o._view_ptr),
                            _owns(o._owns), _dims(o._dims), _lb(o._lb) {
        _p = _is_view() ? _view_ptr : _data.data();
        // o's storage moved away; make o a safe empty owning (no dangling _p).
        o._view_ptr = nullptr; o._p = o._data.data(); o._owns = true;
    }

    arr& operator=(const arr& other) {
        if ((const void*)this == (const void*)&other) return *this;
        _dims = other._dims;
        _lb = other._lb;
        if (_is_view()) {
            // View: write other's elements INTO the view's memory
            int total = capacity();
            const T* src = other._is_view() ? other._view_ptr : other._data.data();
            std::copy(src, src + total, _view_ptr);
        } else {
            // Owning: deep-copy data.  A non-owning other keeps its elements
            // behind _view_ptr (its _data storage is empty), so copy the
            // pointed-to elements instead of the empty backing storage.
            if (other._is_view()) {
                int total = other.capacity();
                _data.resize(total);
                std::copy(other._view_ptr, other._view_ptr + total,
                          _data.data());
            } else {
                _data = other._data;
            }
            _view_ptr = nullptr;
        }
        _p = _is_view() ? _view_ptr : _data.data();
        return *this;
    }

    // Owning: construct with dimensions, UNINITIALIZED.  This is the
    // gfortran default (no -finit-local-zero): a local array is plain
    // uninitialized memory, and reading before writing is UB exactly as in
    // Fortran.  Zero-filling belongs to the --finit-local-zero conversion,
    // which emits the fill constructor below (declaration = assignment);
    // DATA-initializer semantics is defined Fortran behavior and keeps its
    // own zero-fill.  Measured: the unconditional zero-fill (g++ lowered
    // setZero to calloc) cost 1.23B instructions/deck vs the Fortran
    // reference's 0.18B at identical allocation counts.
    explicit arr(std::array<int, N> dims) : _dims(dims) {
        int s = 1; for (auto d : dims) s *= d;
        _data.resize(s);
        _p = _data.data();
        _lb.fill(1);
    }

    // Owning: construct with dimensions + lower bounds (Fortran non-1
    // lower-bound array, e.g. a temporary materializing an array-valued
    // function result declared ``REAL :: F(-1:1)``).  Element addressing is
    // 1-based-with-_lb (operator() subtracts _lb), so the caller index maps
    // to the same storage slot the Fortran callee wrote via its descriptor.
    arr(std::array<int, N> dims, std::array<int, N> lb) : _dims(dims), _lb(lb) {
        int s = 1; for (auto d : dims) s *= d;
        _data.resize(s);
        _p = _data.data();
    }

    // Owning: variadic dimension constructor (uninitialized — see the
    // dims ctor above for why).
    template<typename... D, std::enable_if_t<(sizeof...(D) == N) && (std::is_convertible_v<D, int> && ...), int> = 0>
    explicit arr(D... dims) : _dims{static_cast<int>(dims)...} {
        int s = 1; for (auto d : _dims) s *= d;
        _data.resize(s);
        _p = _data.data();
        _lb.fill(1);
    }

    // Fill constructor: create 1D array of given size, fill all elements with val
    // Constrained to N==1 so multi-dim variadic constructor is not shadowed.
    template<typename U = T, std::enable_if_t<_is_eigen_type_v<U> && N == 1, int> = 0>
    arr(int d1, U fill_val) : _dims{d1} {
        int s = d1;
        _data.resize(s);
        _p = _data.data();
        _lb.fill(1);
        std::fill(_data.begin(), _data.end(), fill_val);
    }
    template<typename U = T, std::enable_if_t<!_is_eigen_type_v<U> && N == 1, int> = 0>
    arr(int d1, const U& fill_val) : _dims{d1} {
        int s = d1;
        _data.resize(s);
        _p = _data.data();
        _lb.fill(1);
        std::fill(_data.begin(), _data.end(), fill_val);
    }

    // Multi-dim fill constructor — the --finit-local-zero conversion emits
    // this (declaration = assignment), mirroring gfortran's opt-in flag:
    // locals of INTEGER/REAL/COMPLEX kind initialize to zero and CHARACTER
    // to null bytes, so the element type is deliberately unconstrained —
    // a rank>=2 CHARACTER local takes this same path, and the by-value
    // overload above stays Eigen-only, so there is no ambiguity.
    // The condition must mention U: a constraint reading only the CLASS
    // parameter N is evaluated when arr<T,N> is instantiated (a hard error
    // for N==1) instead of during overload resolution.
    template<typename U = T,
             std::enable_if_t<(N >= 2) && std::is_same_v<U, T>, int> = 0>
    arr(std::array<int, N> dims, const U& fill_val) : _dims(dims) {
        int s = 1; for (auto d : dims) s *= d;
        _data.resize(s);
        _p = _data.data();
        _lb.fill(1);
        std::fill(_data.begin(), _data.end(), fill_val);
    }

    // Initializer-list constructor (1D)
    arr(std::initializer_list<T> il) : _dims{static_cast<int>(il.size())} {
        _lb.fill(1);
        _data.resize(il.size());
        _p = _data.data();
        std::copy(il.begin(), il.end(), _data.data());
    }

    // Owning: dims + flat initializer list (column-major), zero-filling any
    // elements beyond the list — Fortran DATA compile-time static-init
    // semantics for multi-dim arrays (a DATA value list fills the array in
    // column-major storage order, and unmentioned elements stay zero).
    arr(std::array<int, N> dims, std::initializer_list<T> il) : _dims(dims) {
        _lb.fill(1);
        int s = 1; for (auto d : dims) s *= d;
        _data.resize(s);
        _p = _data.data();
        if constexpr (_is_arithmetic_elem) _data.setZero();
        else std::fill(_data.begin(), _data.end(), T{});
        std::copy(il.begin(), il.end(), _data.data());
    }

    // Owning: construct from const pointer + dims (copies data)
    arr(const T* src, std::array<int, N> dims) : _dims(dims) {
        int s = 1; for (auto d : dims) s *= d;
        _data.resize(s);
        _p = _data.data();
        std::copy(src, src + s, _data.data());
        _lb.fill(1);
    }

    // Non-owning: construct from non-const pointer + dims (view, no copy)
    arr(T* src, std::array<int, N> dims)
        : _view_ptr(src), _dims(dims) { _lb.fill(1); _p = _view_ptr; _owns = false; }

    // Non-owning 1D view over a raw C array section: arr(base + lo - 1, cnt)
    // — used for fixed-size derived-type member sections (Fortran
    // ``member(lo:hi)`` where the member is ``T member[N]``, which has no
    // .slice()).  Writes through the view land in the member's storage.
    template<int M = N, std::enable_if_t<M == 1, int> = 0>
    arr(T* src, int cnt) : _view_ptr(src), _dims{cnt} { _lb.fill(1); _p = _view_ptr; _owns = false; }

    // Non-owning: construct from pointer + dims + lower bounds (view, no copy)
    arr(T* src, std::array<int, N> dims, std::array<int, N> lb)
        : _view_ptr(src), _dims(dims), _lb(lb) { _p = _view_ptr; _owns = false; }

    // Move from storage (owning)
    arr(Storage&& data, std::array<int, N> dims)
        : _data(std::move(data)), _dims(dims) { _lb.fill(1); }

    // ── Ownership query ──
    bool _is_view() const { return _view_ptr != nullptr; }

    // ── Materialization hook ──
    // An f2c::arr is already the materialized form: return itself.  Generic
    // intrinsic overloads (e.g. matmul over native-Fortran descriptor slice
    // views) call to_arr() on every operand so arr and slice_view can be
    // treated uniformly — the shape-preserving mirror of
    // fortran_array::to_arr() / slice_view::to_arr() (audit 3.14/3.14a).
    const arr& to_arr() const { return *this; }

    // ── 1-based Fortran indexing (also provides flat access for any ND) ──
    // A view is a window over real memory (COMMON buffer, actual argument
    // storage): Fortran compilers without bounds checking treat an
    // out-of-range index as a plain memory access, so a negative index reads
    // the adjacent memory (e.g. the preceding COMMON variable) exactly like
    // the original program.  Only the owning storage keeps the negative-index
    // sink: reading before an Eigen buffer is genuine UB that cannot be made
    // reproducible, so it stays a safe zero.
    // Single-index access on any rank: 1-based with the array's lower
    // bound (the historical dedicated 1-arg overload's semantics) — this
    // is the runtime-internal fill idiom ``result(++out)`` on any rank.
    // The negative-index sink is kept for the owning path, matching the
    // original 1-D behavior (reading before an Eigen buffer is genuine UB).
    // A zero-extent owning array (``arr<T> a(0)`` — e.g. an automatic array
    // sized by a module variable that still holds 0 at procedure entry) has
    // no backing storage (``data() == nullptr``); an index write is a
    // guaranteed nullptr deref, whereas gfortran's alloca(0)-sized automatic
    // array hands back writable memory and the out-of-range store survives.
    // The null-store UB cannot be made reproducible either, so it shares the
    // same safe sink (gap_module_auto_array_modvar_dim).
    T& operator()(int i) {
        int _idx = i - _lb[0];
        // All paths go through the unified _p (no direct _data member access
        // in the hot path).  Views (the dense-loop case in numeric kernels)
        // fall through to `_p[_idx]` branch-free; owning is the rare path
        // that takes the negative-index sink.  This was 2x faster than the
        // old per-access view/sink branching on the perf_gmmats repro (g++
        // could not hoist _view_ptr/_lb when the Eigen _data member stayed
        // reachable in the same path).
        if (__builtin_expect(_owns, 0)) {
            if (__builtin_expect(_idx < 0 || _p == nullptr, 0)) { static T _sink{}; return _sink; }
        }
        return _p[_idx];
    }
    const T& operator()(int i) const {
        int _idx = i - _lb[0];
        if (__builtin_expect(_owns, 0)) {
            if (__builtin_expect(_idx < 0 || _p == nullptr, 0)) { static T _sink{}; return _sink; }
        }
        return _p[_idx];
    }

    // Fortran-style N-dimensional access: one variadic template replaces
    // what would otherwise be a hand-written overload per rank (Fortran
    // allows up to 7).  The flat offset is computed in column-major order
    // over the argument dimensions; all indices must be convertible to
    // int (a scalar COMMON reference ``common_ref<T>`` converts implicitly
    // via ``operator T&()`` — the pre-template overloads accepted it, so
    // the variadic form must too) and their count must equal the array
    // rank.  The negative-index sink is kept only for the owning 1-D path,
    // matching the historical behavior of the dedicated 1-D overload.
    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2) && (sizeof...(I) == N)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    T& operator()(I... idx) {
        int is[] = {static_cast<int>(idx)...};
        int _idx = 0, _stride = 1;
        for (int d = 0; d < (int)sizeof...(I); ++d) {
            _idx += (is[d] - _lb[d]) * _stride;
            _stride *= _dims[d];
        }
        if (__builtin_expect(_owns, 0)) {
            if (__builtin_expect(_idx < 0 || _p == nullptr, 0)) { static T _sink{}; return _sink; }
        }
        return _p[_idx];
    }
    template<typename... I,
             std::enable_if_t<(sizeof...(I) >= 2) && (sizeof...(I) == N)
                 && (std::is_convertible_v<std::decay_t<I>, int> && ...), int> = 0>
    const T& operator()(I... idx) const {
        int is[] = {static_cast<int>(idx)...};
        int _idx = 0, _stride = 1;
        for (int d = 0; d < (int)sizeof...(I); ++d) {
            _idx += (is[d] - _lb[d]) * _stride;
            _stride *= _dims[d];
        }
        if (__builtin_expect(_owns, 0)) {
            if (__builtin_expect(_idx < 0 || _p == nullptr, 0)) { static T _sink{}; return _sink; }
        }
        return _p[_idx];
    }

    // 0-based flat access (DEPRECATED — use operator() instead)
    T& operator[](int i) { return _p[i]; }
    const T& operator[](int i) const { return _p[i]; }

    // Cross-type array copy (e.g. arr<long>=arr<int> with element-wise conversion)
    template<typename U, std::enable_if_t<!std::is_same_v<U, T>, int> = 0>
    arr& operator=(const arr<U, N>& other) {
        int cap = capacity();
        int n = cap < other.capacity() ? cap : other.capacity();
        T* dest = _is_view() ? _view_ptr : _data.data();
        const U* src = other._is_view() ? other._view_ptr : other._data.data();
        for (int i = 0; i < n; i++) dest[i] = static_cast<T>(src[i]);
        return *this;
    }

    // Cross-RANK copy: ``arr<T,N> = arr<T,1>``, i.e. a whole array (or the
    // rank-1 view a section lowers to) assigned to a rank-N target.  The
    // elements copy linearly, which is exactly Fortran's rule for the
    // contiguous column-major storage both sides are views of.
    //
    // Needed because a rank-1 operand IS an arr, so the to_arr()-based
    // overload below — guarded by ``!_is_arr_type`` — does not accept it, and
    // the same-N overload above requires N to match.  Without this, a legal
    // section assignment had no candidate:
    //
    //   slaqz2.cpp:45: error: no match for 'operator=' (operand types are
    //     'f2c::arr<float, 2>' and 'f2c::arr<float, 1>')
    //     h = b.slice(f2c::range{ihi-1,ihi}, f2c::range{ihi-2,ihi});
    //   <- slaqz2.f:192  H = B( IHI-1:IHI, IHI-2:IHI )
    //
    // The operand is constrained to BE an arr with a DIFFERENT rank; a
    // scalar must not deduce this template (an early version defaulted the
    // parameter type and made every ``a = 0`` ambiguous), and same-rank
    // operands keep the dedicated overload above.
    template<int M, typename U,
             std::enable_if_t<(M != N) && _is_arr_type<arr<U, M>>::value, int> = 0>
    arr& operator=(const arr<U, M>& other) {
        int cap = capacity();
        int n = cap < other.capacity() ? cap : other.capacity();
        T* dest = _is_view() ? _view_ptr : _data.data();
        const U* src = other.data();
        for (int i = 0; i < n; ++i) dest[i] = static_cast<T>(src[i]);
        return *this;
    }

    // Assign from any array-shaped operand exposing to_arr() (a
    // fortran_array section slice_view or materialized descriptor) — the
    // assignment-side mirror of the materialization hook (arr::to_arr /
    // fortran_array::to_arr / slice_view::to_arr, audit 3.14/3.14a).
    // Fortran ``a = section`` copies the section's elements shape-for-shape
    // in column-major order; the operand converts through to_arr() to a
    // 1-based arr and element-copies (min-capacity, like the cross-type
    // operator= above).
    template <typename V, typename AV = decltype(std::declval<const V&>().to_arr()),
              std::enable_if_t<_has_to_arr<V>::value
                  && !_is_arr_type<std::decay_t<V>>::value
                  && _is_arr_type<std::decay_t<AV>>::value, int> = 0>
    arr& operator=(const V& other) {
        auto av = other.to_arr();
        int cap = capacity();
        int n = cap < av.capacity() ? cap : av.capacity();
        T* dest = _is_view() ? _view_ptr : _data.data();
        const auto* src = av.data();
        for (int i = 0; i < n; ++i) dest[i] = static_cast<T>(src[i]);
        return *this;
    }

    // Scalar assignment (copies value to all elements)
    template<typename U = T, std::enable_if_t<_is_eigen_type_v<U>, int> = 0>
    void operator=(U val) {
        if (_is_view()) { for (int i = 0; i < capacity(); i++) _view_ptr[i] = val; }
        else { std::fill(_data.begin(), _data.end(), val); }
    }
    // Non-arithmetic scalar assignment (e.g. f2c::fstring<N>).
    // Array-shaped operands (any type exposing to_arr(), e.g. a
    // fortran_array slice_view) are excluded — they bind the
    // to_arr()-based array assignment instead of this scalar path.
    template<typename U = T, std::enable_if_t<!_is_eigen_type_v<U>
        && !_has_to_arr<std::decay_t<U>>::value, int> = 0>
    void operator=(const U& val) {
        if (_is_view()) { for (int i = 0; i < capacity(); i++) _view_ptr[i] = val; }
        else { for (int i = 0; i < static_cast<int>(_data.size()); i++) _data.data()[i] = val; }
    }

    // Initializer list (resizes owning 1D arrays when sizes differ;
    //                   copies into multi-dim/view arrays without resize)
    void operator=(std::initializer_list<T> il) {
        int isz = static_cast<int>(il.size());
        if (!_is_view() && N == 1 && static_cast<int>(_data.size()) != isz) {
            resize(isz);
        }
        int cap = capacity();
        int n = isz < cap ? isz : cap;
        T* dest = _is_view() ? _view_ptr : _data.data();
        std::copy(il.begin(), il.begin() + n, dest);
    }

    // Implied-DO assignment: fill array from f2c::ido(...)
    template<typename Func>
    arr& operator=(const implied_do<Func>& ido) {
        int idx = 0;
        int cap = capacity();
        T* dest = _is_view() ? _view_ptr : _data.data();
        ido.for_each([&](auto val) {
            if (idx < cap) {
                dest[idx++] = static_cast<T>(val);
            }
        });
        return *this;
    }

    template<typename ValT>
    arr& operator=(const implied_do_ref<ValT>& ido) {
        int idx = 0;
        int cap = capacity();
        T* dest = _is_view() ? _view_ptr : _data.data();
        ido.for_each([&](auto val) {
            if (idx < cap) {
                dest[idx++] = static_cast<T>(val);
            }
        });
        return *this;
    }

    // write.h compatibility
    int capacity() const {
        if (_is_view() || _data.size() == 0) {
            int s = 1; for (auto d : _dims) s *= d; return s;
        }
        return static_cast<int>(_data.size());
    }
    int size() const { return capacity(); }
    const T* data() const { return _p; }
    T* data() { return _p; }

    // ── View pointer rebind (Cray pointer support) ──
    // Update view pointer + dimensions to point to new memory.
    // The array remains a non-owning view after this call.
    void set_ptr(T* src, std::array<int, N> dims) {
        _view_ptr = src;
        _p = src;
        _owns = false;
        _dims = dims;
        _lb.fill(1);
    }

    // Overload: update view pointer only, keep existing dimensions.
    void set_ptr(T* src) {
        _view_ptr = src;
        _p = src;
        _owns = false;
    }

    // ── Resize (owning only) ──
    int resize(int n) {
        if (_is_view()) return 1;
        try { _data.resize(n); _dims[0] = n; _p = _data.data(); return 0; }
        catch (...) { return 1; }
    }
    // Fortran automatic-length CHARACTER array
    // (``CHARACTER(LEN=<run-time expr>) :: A(n)``): every element's declared
    // length is the same run-time value fixed at procedure entry.  Applies
    // that length to each element (the element type must provide
    // ``resize(n)``, e.g. f2c::fstring_dyn); the template body is
    // instantiated only where called, so arithmetic element types are
    // unaffected.
    void resize_each(size_t n) {
        T* p = data();
        for (int i = 0, c = capacity(); i < c; ++i) p[i].resize(n);
    }
    void clear() { if (!_is_view()) { _data.resize(0); _dims.fill(0); _p = _data.data(); } }

    // Fortran NULLIFY: disassociate pointer (view or owning)
    void deallocate() { clear(); }
    void nullify() {
        _view_ptr = nullptr;
        _p = _data.data();   // owning storage is untouched; point at it
        _dims.fill(0);
        _lb.fill(1);
    }

    // Fortran p => target: bind as non-owning view of another arr's data
    void bind_to(const arr<T, N>& src) {
        _view_ptr = const_cast<T*>(src.data());
        _p = _view_ptr;
        _owns = false;
        _dims = src._dims;
        _lb.fill(1);
    }
    // Fortran p => a(lo:hi): bind as non-owning view of array slice (1D only)
    template<int M = N, std::enable_if_t<M == 1, int> = 0>
    void bind_slice(arr<T, 1>& src, range r) {
        int idx = r.start - src._lb[0];
        int cnt = r.end - r.start + 1;
        _view_ptr = src.data() + idx;
        _p = _view_ptr;
        _owns = false;
        _dims = {cnt};
        _lb.fill(1);
    }
    void shrink_to_fit() {}
    void resize_if_needed(int n) { if (!_is_view() && _data.size() != n) { _data.resize(n); _p = _data.data(); } }

    // ── Multi-dim resize for ALLOCATE(a(5,3,4))
    template<typename... Dims>
    int resize(int first, Dims... rest) {
        static_assert(sizeof...(Dims) + 1 == N,
                      "resize arg count must equal array rank");
        if (_is_view()) return 1;
        try {
            int dims[] = {first, static_cast<int>(rest)...};
            int s = 1;
            for (size_t i = 0; i < sizeof...(rest) + 1; ++i) s *= dims[i];
            _data.resize(s);
            _p = _data.data();
            for (size_t i = 0; i < sizeof...(rest) + 1; ++i) _dims[i] = dims[i];
            return 0;
        } catch (...) { return 1; }
    }

    // Dimension queries
    int extent(int dim) const { return _dims[dim]; }
    const std::array<int, N>& shape() const { return _dims; }
    int lbound(int dim) const { return _lb[dim]; }
    void set_lbound(int dim, int val) { _lb[dim] = val; }
    const std::array<int, N>& dims() const { return _dims; }

    // Address-of: returns pointer to data (ABI compat for &arr)
    T* operator&() { return data(); }
    const T* operator&() const { return data(); }

    // ── _bind: bind to COMMON block memory (for F2C_COMMON macro) ──
    void _bind(char* base, int& offset) {
        T* common_ptr = reinterpret_cast<T*>(base + offset);
        if (_is_view()) {
            _view_ptr = common_ptr;
        } else {
            // Convert to view: point to COMMON memory so writes go to shared storage
            _view_ptr = common_ptr;
        }
        _p = common_ptr;
        _owns = false;
        offset += static_cast<int>(sizeof(T)) * size();
    }

    // ── Row/column proxy for strided assignment ──
    struct row_proxy {
        T* _row_start;
        int _stride;
        int _count;
        row_proxy(T* start, int stride, int count) : _row_start(start), _stride(stride), _count(count) {}
        row_proxy& operator=(std::initializer_list<T> il) {
            int n = static_cast<int>(il.size()) < _count ? static_cast<int>(il.size()) : _count;
            auto it = il.begin();
            for (int i = 0; i < n; i++) _row_start[i * _stride] = *it++;
            return *this;
        }
        // Assign from a 1D array (result of an element-wise expression like
        // a(i,:) = b(i,:) / c) — writes along the row's stride.
        row_proxy& operator=(const arr<T, 1>& src) {
            int n = src.size() < _count ? src.size() : _count;
            for (int i = 0; i < n; i++) _row_start[i * _stride] = src(i + 1);
            return *this;
        }
        // Scalar assignment: a(1,:) = val → broadcasts scalar to all elements
        row_proxy& operator=(T val) {
            for (int i = 0; i < _count; i++) _row_start[i * _stride] = val;
            return *this;
        }
        // Copy from another ROW SECTION (``a(2,:) = b(3,:)``).  WITHOUT this
        // the compiler's IMPLICIT copy assignment wins over every template
        // below — a non-template exact match beats a template that needs a
        // deduction — and merely re-points this proxy's members at the
        // source's memory, leaving the destination's own elements untouched.
        row_proxy& operator=(const row_proxy& src) {
            if (this == &src) return *this;
            int n = src._count < _count ? src._count : _count;
            for (int i = 0; i < n; i++)
                _row_start[i * _stride] = src._row_start[i * src._stride];
            return *this;
        }
        template<typename Src, std::enable_if_t<
            !std::is_arithmetic_v<Src>, int> = 0>
        row_proxy& operator+=(const Src& src) {
            int n = src.size() < _count ? src.size() : _count;
            for (int i = 0; i < n; i++)
                _row_start[i * _stride] += static_cast<T>(src(i + 1));
            return *this;
        }
        template<typename Src, std::enable_if_t<
            !std::is_arithmetic_v<Src>, int> = 0>
        row_proxy& operator-=(const Src& src) {
            int n = src.size() < _count ? src.size() : _count;
            for (int i = 0; i < n; i++)
                _row_start[i * _stride] -= static_cast<T>(src(i + 1));
            return *this;
        }
        template<typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
        row_proxy& operator+=(S val) {
            T v = static_cast<T>(val);
            for (int i = 0; i < _count; i++) _row_start[i * _stride] += v;
            return *this;
        }
        template<typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
        row_proxy& operator-=(S val) {
            T v = static_cast<T>(val);
            for (int i = 0; i < _count; i++) _row_start[i * _stride] -= v;
            return *this;
        }
        int size() const { return _count; }
        int capacity() const { return _count; }
        T* data() { return _row_start; }
        const T* data() const { return _row_start; }
        T& operator[](int i) { return _row_start[i * _stride]; }
        const T& operator[](int i) const { return _row_start[i * _stride]; }
    };
    struct col_proxy {
        T* _col_start;
        int _count;
        col_proxy(T* start, int count) : _col_start(start), _count(count) {}
        col_proxy& operator=(std::initializer_list<T> il) {
            int n = static_cast<int>(il.size()) < _count ? static_cast<int>(il.size()) : _count;
            std::copy(il.begin(), il.begin() + n, _col_start);
            return *this;
        }
        // Assign from a 1D array (result of an element-wise expression like
        // a(:,j) = b(:,j) * c) — the column is contiguous storage.
        col_proxy& operator=(const arr<T, 1>& src) {
            int n = src.size() < _count ? src.size() : _count;
            for (int i = 0; i < n; i++) _col_start[i] = src(i + 1);
            return *this;
        }
        // Scalar assignment: a(:,1) = val → broadcasts scalar to all elements
        col_proxy& operator=(T val) {
            for (int i = 0; i < _count; i++) _col_start[i] = val;
            return *this;
        }
        // Copy from another COLUMN SECTION (``a(:,2) = b(:,4)``) — see the
        // note on row_proxy: the implicit copy assignment would win over the
        // templates below and copy the proxy, not the elements.
        col_proxy& operator=(const col_proxy& src) {
            if (this == &src) return *this;
            int n = src._count < _count ? src._count : _count;
            for (int i = 0; i < n; i++) _col_start[i] = src._col_start[i];
            return *this;
        }
        // Compound assignment (a(:,j) = a(:,j) + expr lowered to
        // a.col(j) += expr): fused read-modify-write on the column's own
        // storage — no RHS slice view or result temporary.  Array RHS
        // walks elementwise; arithmetic RHS broadcasts (a(:,j) += val).
        template<typename Src, std::enable_if_t<
            !std::is_arithmetic_v<Src>, int> = 0>
        col_proxy& operator+=(const Src& src) {
            int n = src.size() < _count ? src.size() : _count;
            for (int i = 0; i < n; i++) _col_start[i] += static_cast<T>(src(i + 1));
            return *this;
        }
        template<typename Src, std::enable_if_t<
            !std::is_arithmetic_v<Src>, int> = 0>
        col_proxy& operator-=(const Src& src) {
            int n = src.size() < _count ? src.size() : _count;
            for (int i = 0; i < n; i++) _col_start[i] -= static_cast<T>(src(i + 1));
            return *this;
        }
        template<typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
        col_proxy& operator+=(S val) {
            T v = static_cast<T>(val);
            for (int i = 0; i < _count; i++) _col_start[i] += v;
            return *this;
        }
        template<typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
        col_proxy& operator-=(S val) {
            T v = static_cast<T>(val);
            for (int i = 0; i < _count; i++) _col_start[i] -= v;
            return *this;
        }
        int size() const { return _count; }
        int capacity() const { return _count; }
        T* data() { return _col_start; }
        const T* data() const { return _col_start; }
        T& operator[](int i) { return _col_start[i]; }
        const T& operator[](int i) const { return _col_start[i]; }
    };

    // ── Partial row/column range proxy ──
    // Fortran a(i, lo:hi) = rhs / a(lo:hi, j) = rhs write only the
    // lo..hi section of a row/column (row strides by _dims[0], column
    // is contiguous) — mirroring row_proxy/col_proxy but keeping the
    // range bounds.  Assignment from a 1D array (matmul / element-wise
    // result), a scalar (broadcast) or an initializer list.
    struct range_proxy {
        T* _start;      // first element of the section
        int _stride;    // flat-storage step between section elements
        int _count;     // number of section elements
        range_proxy(T* start, int stride, int count)
            : _start(start), _stride(stride), _count(count) {}
        range_proxy& operator=(std::initializer_list<T> il) {
            int n = static_cast<int>(il.size()) < _count ? static_cast<int>(il.size()) : _count;
            auto it = il.begin();
            for (int i = 0; i < n; i++) _start[i * _stride] = *it++;
            return *this;
        }
        // Assign from a 1D array (result of an element-wise expression
        // like a(i, 2:5) = matmul(...) / b(i, 2:5) * c) — writes the
        // section in Fortran order.
        range_proxy& operator=(const arr<T, 1>& src) {
            int n = src.size() < _count ? src.size() : _count;
            for (int i = 0; i < n; i++) _start[i * _stride] = src(i + 1);
            return *this;
        }
        // Scalar assignment: a(i, 2:5) = val → broadcasts to all elements
        range_proxy& operator=(T val) {
            for (int i = 0; i < _count; i++) _start[i * _stride] = val;
            return *this;
        }
        // Copy from another RANGE SECTION (``a(i, 2:5) = b(j, 1:4)``) — see
        // the note on row_proxy: the implicit copy assignment would win over
        // the templates below and copy the proxy, not the elements.
        range_proxy& operator=(const range_proxy& src) {
            if (this == &src) return *this;
            int n = src._count < _count ? src._count : _count;
            for (int i = 0; i < n; i++)
                _start[i * _stride] = src._start[i * src._stride];
            return *this;
        }
        template<typename Src, std::enable_if_t<
            !std::is_arithmetic_v<Src>, int> = 0>
        range_proxy& operator+=(const Src& src) {
            int n = src.size() < _count ? src.size() : _count;
            for (int i = 0; i < n; i++)
                _start[i * _stride] += static_cast<T>(src(i + 1));
            return *this;
        }
        template<typename Src, std::enable_if_t<
            !std::is_arithmetic_v<Src>, int> = 0>
        range_proxy& operator-=(const Src& src) {
            int n = src.size() < _count ? src.size() : _count;
            for (int i = 0; i < n; i++)
                _start[i * _stride] -= static_cast<T>(src(i + 1));
            return *this;
        }
        template<typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
        range_proxy& operator+=(S val) {
            T v = static_cast<T>(val);
            for (int i = 0; i < _count; i++) _start[i * _stride] += v;
            return *this;
        }
        template<typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
        range_proxy& operator-=(S val) {
            T v = static_cast<T>(val);
            for (int i = 0; i < _count; i++) _start[i * _stride] -= v;
            return *this;
        }
        int size() const { return _count; }
        int capacity() const { return _count; }
        T& operator[](int i) { return _start[i * _stride]; }
        const T& operator[](int i) const { return _start[i * _stride]; }
    };

    // ── Slice proxy for range assignment ──
    struct slice_proxy {
        T* _start;
        int _count;
        slice_proxy(T* start, int count) : _start(start), _count(count) {}
        slice_proxy& operator=(std::initializer_list<T> il) {
            int n = static_cast<int>(il.size()) < _count ? static_cast<int>(il.size()) : _count;
            std::copy(il.begin(), il.begin() + n, _start);
            return *this;
        }
        // Assign from a 1D array (result of element-wise expression like a(1:3) = b(1:3) + c(1:3))
        slice_proxy& operator=(const arr<T, 1>& src) {
            int n = src.size() < _count ? src.size() : _count;
            for (int i = 0; i < n; i++) _start[i] = src(i + 1);
            return *this;
        }
        // Scalar assignment: arr(2:4) = val → broadcasts scalar to all elements
        slice_proxy& operator=(T val) {
            for (int i = 0; i < _count; i++) _start[i] = val;
            return *this;
        }
        // Copy from another SECTION SLICE (``x(1:n) = y(1:n)``).  WITHOUT this
        // the compiler's IMPLICIT copy assignment wins over the templates
        // below — a non-template exact match beats a template that needs a
        // deduction — so the statement merely re-points THIS proxy at the
        // source's memory and copies no elements at all.  Corpus:
        // `dchkdmd.f90:385 SINGVX(1:N) = WORK(1:N)` left SINGVX holding
        // uninitialised heap (read back as 5.13E-310), failing every DGEDMD
        // check and, through the pass branch's `READ(5,*)`, the whole `dmd`
        // driver with `End of file`.
        slice_proxy& operator=(const slice_proxy& src) {
            if (this == &src) return *this;
            int n = src._count < _count ? src._count : _count;
            for (int i = 0; i < n; i++) _start[i] = src._start[i];
            return *this;
        }
        // Assign from a rank-1 slice-like view (e.g.
        // fortran_array<T,1>::slice_view<1> — a USE-imported or own-module
        // ALLOCATABLE array section, ``x(lo:hi) = r(lo:hi)``).  The view
        // exposes to_arr() returning a 1-based arr<T,1> in column-major
        // element order — the same order this proxy writes — so a
        // section-to-section copy is one runtime call.  Template: array_v2.h
        // is included BY fortran_descriptor.h, so it cannot name slice_view
        // directly.  Constrained to class types (never scalar / initializer
        // list) so it cannot shadow the non-template overloads above: on i8
        // builds T is long and a plain int literal like ``arr(1:2) = 133``
        // would otherwise select the template by exact match over the
        // conversion-to-T scalar overload.
        template <typename SliceLike,
                  std::enable_if_t<std::is_class_v<std::decay_t<SliceLike>>
                      && !std::is_same_v<std::decay_t<SliceLike>,
                                         std::initializer_list<T>>, int> = 0>
        slice_proxy& operator=(const SliceLike& src) {
            arr<T, 1> av = src.to_arr();
            int n = static_cast<int>(av.size()) < _count
                ? static_cast<int>(av.size()) : _count;
            for (int i = 0; i < n; i++) _start[i] = av(i + 1);
            return *this;
        }
        int size() const { return _count; }
        int capacity() const { return _count; }
        T* data() { return _start; }
        const T* data() const { return _start; }
        // Materialize this contiguous section as a 1-based arr<T,1> — the
        // "slice-like" protocol consumed by fortran_array::slice_view's
        // generic operator=, so a section-to-section copy works in both
        // directions (``x(lo:hi) = r(lo:hi)`` and ``r(lo:hi) = x(lo:hi)``).
        arr<T, 1> to_arr() const {
            arr<T, 1> result(_count);
            for (int i = 0; i < _count; i++) result(i + 1) = _start[i];
            return result;
        }
        T& operator[](int i) { return _start[i]; }
        const T& operator[](int i) const { return _start[i]; }
    };

    // ── slice_proxy arithmetic operators (return arr<T,1>) ──
    friend arr<T, 1> operator-(const slice_proxy& a, const slice_proxy& b) {
        int n = std::min(a._count, b._count);
        arr<T, 1> result(n);
        for (int i = 0; i < n; i++) result._data[i] = a._start[i] - b._start[i];
        return result;
    }
    friend arr<T, 1> operator+(const slice_proxy& a, const slice_proxy& b) {
        int n = std::min(a._count, b._count);
        arr<T, 1> result(n);
        for (int i = 0; i < n; i++) result._data[i] = a._start[i] + b._start[i];
        return result;
    }
    friend arr<T, 1> operator*(const slice_proxy& a, const slice_proxy& b) {
        int n = std::min(a._count, b._count);
        arr<T, 1> result(n);
        for (int i = 0; i < n; i++) result._data[i] = a._start[i] * b._start[i];
        return result;
    }
    friend arr<T, 1> operator/(const slice_proxy& a, const slice_proxy& b) {
        int n = std::min(a._count, b._count);
        arr<T, 1> result(n);
        for (int i = 0; i < n; i++) result._data[i] = a._start[i] / b._start[i];
        return result;
    }

    // ── slice_proxy mixed arithmetic ──
    // Fortran array-section expressions combine the section view with a
    // whole-array operand (the materialized form of any array expression
    // the lowering emits, e.g. ``A(K+1:K+3) = A(K+1:K+3) + NORMAL*PSH*4.0``
    // → ``a.slice(...) + normal * psh * 4.0``) or with a scalar broadcast
    // (``A(4:6) = A(4:6) / 2.0``).  Both are element-wise and return a
    // fresh owning arr — the same semantics as the slice∘slice friends
    // above.  Both operand orders occur (``A(1:3) + B`` / ``B + A(1:3)``,
    // ``2.0 * A(1:3)`` / ``A(1:3) * 2.0``).
    // ── slice ∘ arr<T,1> ──
    friend arr<T, 1> operator+(const slice_proxy& a, const arr<T, 1>& b) {
        int n = std::min(a._count, b.capacity());
        arr<T, 1> result(n);
        for (int i = 0; i < n; i++) result._data[i] = a._start[i] + b.data()[i];
        return result;
    }
    friend arr<T, 1> operator-(const slice_proxy& a, const arr<T, 1>& b) {
        int n = std::min(a._count, b.capacity());
        arr<T, 1> result(n);
        for (int i = 0; i < n; i++) result._data[i] = a._start[i] - b.data()[i];
        return result;
    }
    friend arr<T, 1> operator*(const slice_proxy& a, const arr<T, 1>& b) {
        int n = std::min(a._count, b.capacity());
        arr<T, 1> result(n);
        for (int i = 0; i < n; i++) result._data[i] = a._start[i] * b.data()[i];
        return result;
    }
    friend arr<T, 1> operator/(const slice_proxy& a, const arr<T, 1>& b) {
        int n = std::min(a._count, b.capacity());
        arr<T, 1> result(n);
        for (int i = 0; i < n; i++) result._data[i] = a._start[i] / b.data()[i];
        return result;
    }
    // ── arr<T,1> ∘ slice ──
    friend arr<T, 1> operator+(const arr<T, 1>& a, const slice_proxy& b) {
        int n = std::min(a.capacity(), b._count);
        arr<T, 1> result(n);
        for (int i = 0; i < n; i++) result._data[i] = a.data()[i] + b._start[i];
        return result;
    }
    friend arr<T, 1> operator-(const arr<T, 1>& a, const slice_proxy& b) {
        int n = std::min(a.capacity(), b._count);
        arr<T, 1> result(n);
        for (int i = 0; i < n; i++) result._data[i] = a.data()[i] - b._start[i];
        return result;
    }
    friend arr<T, 1> operator*(const arr<T, 1>& a, const slice_proxy& b) {
        int n = std::min(a.capacity(), b._count);
        arr<T, 1> result(n);
        for (int i = 0; i < n; i++) result._data[i] = a.data()[i] * b._start[i];
        return result;
    }
    friend arr<T, 1> operator/(const arr<T, 1>& a, const slice_proxy& b) {
        int n = std::min(a.capacity(), b._count);
        arr<T, 1> result(n);
        for (int i = 0; i < n; i++) result._data[i] = a.data()[i] / b._start[i];
        return result;
    }
    // ── slice ∘ scalar / scalar ∘ slice (broadcast) ──
    template<typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
    friend arr<T, 1> operator+(const slice_proxy& a, S s) {
        arr<T, 1> result(a._count);
        for (int i = 0; i < a._count; i++) result._data[i] = a._start[i] + static_cast<T>(s);
        return result;
    }
    template<typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
    friend arr<T, 1> operator-(const slice_proxy& a, S s) {
        arr<T, 1> result(a._count);
        for (int i = 0; i < a._count; i++) result._data[i] = a._start[i] - static_cast<T>(s);
        return result;
    }
    template<typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
    friend arr<T, 1> operator*(const slice_proxy& a, S s) {
        arr<T, 1> result(a._count);
        for (int i = 0; i < a._count; i++) result._data[i] = a._start[i] * static_cast<T>(s);
        return result;
    }
    template<typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
    friend arr<T, 1> operator/(const slice_proxy& a, S s) {
        arr<T, 1> result(a._count);
        for (int i = 0; i < a._count; i++) result._data[i] = a._start[i] / static_cast<T>(s);
        return result;
    }
    template<typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
    friend arr<T, 1> operator+(S s, const slice_proxy& a) { return a + static_cast<T>(s); }
    template<typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
    friend arr<T, 1> operator-(S s, const slice_proxy& a) { return a - static_cast<T>(s); }
    template<typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
    friend arr<T, 1> operator*(S s, const slice_proxy& a) { return a * static_cast<T>(s); }
    template<typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
    friend arr<T, 1> operator/(S s, const slice_proxy& a) { return a / static_cast<T>(s); }

    // ── slice range resolution ──
    // A 0 bound is the full-range marker (start==0 → lbound, end==0 →
    // ubound): deferred-shape (allocatable/pointer/assumed-shape) arrays
    // have runtime-only extents, so lowering cannot expand ':' to a
    // compile-time literal — the same contract fortran_descriptor.h's
    // slice_view implements.  0 is never a legal Fortran index (lbound ≥ 1).
    int _range_start(const range& r, int dim) const {
        return r.start == 0 ? _lb[dim] : r.start;
    }
    int _range_end(const range& r, int dim) const {
        return r.end == 0 ? _lb[dim] + _dims[dim] - 1 : r.end;
    }

    // ── Multi-dim slice contiguity (column-major) ──
    // The shared _slice_contiguous free function is defined above the
    // struct; these slice entry points pass their per-dimension
    // start/end/step/dims/lb lists to it.
    // Non-owning 1D view of a contiguous section (column-major run of the
    // backing store starting at flat offset ``start_flat``).
    arr<T, 1> _contiguous_slice_view(int start_flat, long long count) {
        T* base = _is_view() ? _view_ptr : _data.data();
        return arr<T, 1>(base + start_flat, (int)count);
    }

    // 1D slice: arr.slice({3, 10}) → elements 3..10 (contiguous)
    template<int M = N, std::enable_if_t<M == 1, int> = 0>
    slice_proxy slice(range r) {
        int s = _range_start(r, 0);
        int e = _range_end(r, 0);
        int idx = s - _lb[0];
        int cnt = e - s + 1;
        if (_is_view()) return {_view_ptr + idx, cnt};
        return {_data.data() + idx, cnt};
    }

    // Strided 1D slice: arr.slice_stride({1, 10, 3}) → elements 1, 4, 7, 10;
    // a descending step ({9, 1, -2}) → 9, 7, 5, 3, 1 (audit round 12 F1).
    // Walks in the stride's own direction: ascending from s up to e, or a
    // negative step descending from s down to e.  A wrong-direction section
    // (e.g. {1, 9, -2} — lo<hi with a negative step) is legal-Fortran EMPTY
    // and yields zero elements (count clamps to 0).
    template<int M = N, std::enable_if_t<M == 1, int> = 0>
    arr<T, 1> slice_stride(range r) {
        int s = _range_start(r, 0);
        int e = _range_end(r, 0);
        int st = r.step;
        if (st == 0) return arr<T, 1>(0);      // degenerate stride — no elements
        int cnt;
        if (st > 0) {
            if (s > e) return arr<T, 1>(0);    // ascending, empty
            cnt = (e - s) / st + 1;
        } else {
            if (s < e) return arr<T, 1>(0);    // descending, empty
            cnt = (s - e) / (-st) + 1;
        }
        arr<T, 1> result(cnt);
        int out = 0;
        for (int i = s; st > 0 ? i <= e : i >= e; i += st) {
            int flat = i - _lb[0];
            result._data[out++] = _is_view() ? _view_ptr[flat] : _data.data()[flat];
        }
        return result;
    }

    // ── All-range slice: one variadic template (any rank >= 2) ──
    // arr.slice({1,3}, {2,4}) / ({1,3},{2,4},{5,6}) / ... — every
    // subscript is a range, so the section is the whole selected region
    // flattened into arr<T,1> in column-major order (the historical flat
    // semantics of the per-rank 2-D/3-D/4-D overloads).  A contiguous run
    // returns a non-owning view so writes (INTENT(OUT)/call actuals) reach
    // the caller's storage; a strided or partial section copies.
    template<typename... R,
             std::enable_if_t<(sizeof...(R) >= 2) && (sizeof...(R) <= N)
                 && (std::is_same_v<std::decay_t<R>, range> && ...), int> = 0>
    arr<T, 1> slice(R... rs) {
        constexpr int D = sizeof...(R);
        range rarr[D] = {rs...};
        int starts[D], ends[D], steps[D], cnts[D];
        long long total = 1;
        for (int d = 0; d < D; ++d) {
            starts[d] = _range_start(rarr[d], d);
            ends[d] = _range_end(rarr[d], d);
            steps[d] = rarr[d].step;
            cnts[d] = (ends[d] - starts[d]) / steps[d] + 1;
            total *= cnts[d];
        }
        if (_slice_contiguous(D, starts, ends, steps, _dims, _lb)) {
            int start_flat = 0, stride = 1;
            for (int d = 0; d < D; ++d) {
                start_flat += (starts[d] - _lb[d]) * stride;
                stride *= _dims[d];
            }
            return _contiguous_slice_view(start_flat, total);
        }
        arr<T, 1> result((int)total);
        T* base = _is_view() ? _view_ptr : _data.data();
        int out = 0;
        // Column-major linear walk (dim 0 innermost), mirroring the
        // compiler's pack of a discontiguous section.
        for (long long lin = 0; lin < total; ++lin) {
            long long rem = lin;
            int src = 0, stride = 1;
            for (int d = 0; d < D; ++d) {
                int c = rem % cnts[d];
                rem /= cnts[d];
                src += (starts[d] + c * steps[d] - _lb[d]) * stride;
                stride *= _dims[d];
            }
            result(++out) = base[src];
        }
        return result;
    }

    // ── Variadic slice: the ONE implementation for every fixed-index ──
    // Each argument is a `range` (lowered as ``range{lo, hi[, step]}``) or
    // a scalar ``int`` (fixed subscript, folded into the flat offset).
    // Output rank = number of range arguments.  This single template
    // serves every combination with at least one fixed int (2-D/3-D/4-D/
    // 5-D/...), e.g. A(:,K,L,M) → slice(range{1,3}, K, L, M) and
    // A(K,L,M,:) → slice(K, L, M, range{1,7}), replacing what used to be
    // a 2^N-member overload family.  The all-range forms (every argument a
    // range) live in the variadic all-range template above (flat arr<T,1>
    // semantics) and the 1-D slice(range) keeps its slice_proxy write
    // path — the enable_if below requires at least one fixed int, so the
    // two variadic templates never compete for the same call.
    template<typename... Args>
    static constexpr int _slice_range_count =
        (0 + ... + (std::is_same_v<std::decay_t<Args>, range> ? 1 : 0));

    template<typename... Args,
             std::enable_if_t<(sizeof...(Args) >= 1) && (sizeof...(Args) <= N)
                 && ((std::is_same_v<std::decay_t<Args>, range>
                      || std::is_convertible_v<std::decay_t<Args>, int>) && ...)
                 && (std::is_convertible_v<std::decay_t<Args>, int> || ...), int> = 0>
    auto slice(Args... args) -> arr<T, _slice_range_count<Args...>> {
        return _slice_variadic_impl(std::index_sequence_for<Args...>{}, args...);
    }

    template<typename... Args, size_t... Is>
    arr<T, _slice_range_count<Args...>> _slice_variadic_impl(
        std::index_sequence<Is...>, Args... args) {
        constexpr int R = _slice_range_count<Args...>;
        // Column-major flat stride of each argument's dimension.
        int stride_src[sizeof...(Args)] = {};
        {
            int acc = 1;
            for (int d = 0; d < (int)sizeof...(Args); ++d) {
                stride_src[d] = acc;
                acc *= _dims[d];
            }
        }
        // Normalize each argument: a range (0-bound markers resolved via
        // _range_start/_range_end) → one output dim (start/end/step, count,
        // source stride); an int → fixed offset only.
        int starts[R] = {}, ends[R] = {}, steps[R] = {};
        int cnts[R] = {}, range_stride[R] = {};
        int start_flat = 0;
        int r_idx = 0;
        // A section is a single contiguous run only when the range dims are
        // the INNERMOST ones (dim 0..R-1); a fixed dim below a range dim
        // breaks the run (e.g. A(2,:,L): flat stride-d0 steps) even though
        // _slice_contiguous over the range dims alone says "contiguous".
        bool prefix_ranges = true;
        auto norm = [&](auto arg, int dim, int stride) {
            if constexpr (std::is_same_v<std::decay_t<decltype(arg)>, range>) {
                if (dim != r_idx) prefix_ranges = false;
                int s = _range_start(arg, dim), e = _range_end(arg, dim);
                starts[r_idx] = s; ends[r_idx] = e; steps[r_idx] = arg.step;
                cnts[r_idx] = (e - s) / arg.step + 1;
                range_stride[r_idx] = stride;
                start_flat += (s - _lb[dim]) * stride;
                ++r_idx;
            } else {
                start_flat += (arg - _lb[dim]) * stride;
            }
        };
        int _unused[] = {0, (norm(args, Is, stride_src[Is]), 0)...};
        (void)_unused;
        // Contiguity over the RANGE dims only — fixed dims contribute a
        // constant offset and never break contiguity.
        bool contig = prefix_ranges
                      && _slice_contiguous(R, starts, ends, steps, _dims, _lb);
        return _slice_finish<R>(start_flat, cnts, steps, range_stride, contig,
                                std::make_index_sequence<R>{});
    }

    template<int R, size_t... Rs>
    arr<T, R> _slice_finish(int start_flat, const int* cnts, const int* steps,
                            const int* range_stride, bool contig,
                            std::index_sequence<Rs...>) {
        T* base = _is_view() ? _view_ptr : _data.data();
        if (contig) {
            // Contiguous section → non-owning view (write-through actuals).
            if constexpr (R == 1) {
                return _contiguous_slice_view(start_flat, (long long)cnts[0]);
            } else {
                return arr<T, R>(base + start_flat,
                                 std::array<int, R>{cnts[Rs]...});
            }
        }
        // Non-contiguous (strided / discontiguous section) → copy, mirroring
        // the compiler pack/unpack of discontiguous actuals.  Output order
        // is column-major (innermost = first range dim), matching Fortran
        // section order; mixed-base decoding walks the output ranks.
        arr<T, R> result(std::array<int, R>{cnts[Rs]...});
        long long total = 1;
        for (int r = 0; r < R; ++r) total *= cnts[r];
        int out = 0;
        for (long long lin = 0; lin < total; ++lin) {
            long long rem = lin;
            int src = start_flat;
            for (int r = 0; r < R; ++r) {
                int c = rem % cnts[r];
                rem /= cnts[r];
                // Each output index c maps to source index
                // start_of_dim + c * step (the range's own step, e.g.
                // A(1, 2:8:2) → c-th element at j = 2 + c*2), times the
                // dimension's column-major stride.
                src += c * steps[r] * range_stride[r];
            }
            result(++out) = base[src];
        }
        return result;
    }

    // Fortran 1-based row/column access (2D only)
    template<int M = N, std::enable_if_t<M == 2, int> = 0>
    row_proxy row(int i) {
        T* base = _is_view() ? _view_ptr : _data.data();
        return row_proxy(base + (i - _lb[0]), _dims[0], _dims[1]);
    }
    template<int M = N, std::enable_if_t<M == 2, int> = 0>
    col_proxy col(int j) {
        T* base = _is_view() ? _view_ptr : _data.data();
        return col_proxy(base + (j - _lb[1]) * _dims[0], _dims[0]);
    }
    // Partial row/column section write: a(i, lo:hi) = rhs /
    // a(lo:hi, j) = rhs → the range_proxy keeps the lo..hi bounds
    // (a plain row(i)/col(j) would write from the section's first
    // column/row onward and land in the wrong place).
    template<int M = N, std::enable_if_t<M == 2, int> = 0>
    range_proxy row(int i, range r) {
        T* base = _is_view() ? _view_ptr : _data.data();
        int lo = _range_start(r, 1);
        int hi = _range_end(r, 1);
        int cnt = (hi - lo) / r.step + 1;
        return range_proxy(
            base + (i - _lb[0]) + (lo - _lb[1]) * _dims[0],
            _dims[0] * r.step, cnt);
    }
    template<int M = N, std::enable_if_t<M == 2, int> = 0>
    range_proxy col(int j, range r) {
        T* base = _is_view() ? _view_ptr : _data.data();
        int lo = _range_start(r, 0);
        int hi = _range_end(r, 0);
        int cnt = (hi - lo) / r.step + 1;
        return range_proxy(
            base + (j - _lb[1]) * _dims[0] + (lo - _lb[0]),
            r.step, cnt);
    }

    // Compound assignment (arithmetic types only)
    template<typename U = T, std::enable_if_t<_is_eigen_type_v<U>, int> = 0>
    arr& operator+=(const arr& o) {
        if (_is_view()) { for (int i = 0; i < capacity(); i++) _view_ptr[i] += o.data()[i]; }
        else { _data += o._data; }
        return *this;
    }
    template<typename U = T, std::enable_if_t<_is_eigen_type_v<U>, int> = 0>
    arr& operator-=(const arr& o) {
        if (_is_view()) { for (int i = 0; i < capacity(); i++) _view_ptr[i] -= o.data()[i]; }
        else { _data -= o._data; }
        return *this;
    }
    template<typename U = T, std::enable_if_t<_is_eigen_type_v<U>, int> = 0>
    arr& operator*=(const arr& o) {
        if (_is_view()) { for (int i = 0; i < capacity(); i++) _view_ptr[i] *= o.data()[i]; }
        else { _data = _data.cwiseProduct(o._data); }
        return *this;
    }
    template<typename U = T, std::enable_if_t<_is_eigen_type_v<U>, int> = 0>
    arr& operator/=(const arr& o) {
        if (_is_view()) { for (int i = 0; i < capacity(); i++) _view_ptr[i] /= o.data()[i]; }
        else { _data = _data.cwiseQuotient(o._data); }
        return *this;
    }
    template<typename U = T, std::enable_if_t<_is_eigen_type_v<U>, int> = 0>
    arr& operator+=(U s) {
        if (_is_view()) { for (int i = 0; i < capacity(); i++) _view_ptr[i] += s; }
        else { _data.array() += s; }
        return *this;
    }
    template<typename U = T, std::enable_if_t<_is_eigen_type_v<U>, int> = 0>
    arr& operator-=(U s) {
        if (_is_view()) { for (int i = 0; i < capacity(); i++) _view_ptr[i] -= s; }
        else { _data.array() -= s; }
        return *this;
    }
    template<typename U = T, std::enable_if_t<_is_eigen_type_v<U>, int> = 0>
    arr& operator*=(U s) {
        if (_is_view()) { for (int i = 0; i < capacity(); i++) _view_ptr[i] *= s; }
        else { _data.array() *= s; }
        return *this;
    }
    template<typename U = T, std::enable_if_t<_is_eigen_type_v<U>, int> = 0>
    arr& operator/=(U s) {
        if (_is_view()) { for (int i = 0; i < capacity(); i++) _view_ptr[i] /= s; }
        else { _data.array() /= s; }
        return *this;
    }
};

// ── Binary operators for arr<T,N> (return new owning arr) ────
// Use Eigen::Map to support both owning and view arrs.
// Only defined for arithmetic element types.
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<T,N> operator+(const arr<T,N>& a, const arr<T,N>& b) {
    arr<T,N> r; r._data = Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity())
                          + Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity());
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<T,N> operator-(const arr<T,N>& a, const arr<T,N>& b) {
    arr<T,N> r; r._data = Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity())
                          - Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity());
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<T,N> operator*(const arr<T,N>& a, const arr<T,N>& b) {
    arr<T,N> r; r._data = Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity())
                          .cwiseProduct(Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()));
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<T,N> operator/(const arr<T,N>& a, const arr<T,N>& b) {
    arr<T,N> r; r._data = Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity())
                          .cwiseQuotient(Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()));
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<T,N> operator-(const arr<T,N>& a) {
    arr<T,N> r; r._data = -Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity());
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}

// Scalar-array operators (arithmetic element types only)
template<typename T, int N, typename S,
         std::enable_if_t<_is_eigen_type_v<T> && (std::is_arithmetic_v<S> || std::is_same_v<S, T>), int> = 0>
inline arr<T,N> operator+(const arr<T,N>& a, S s) {
    arr<T,N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() + static_cast<T>(s)).matrix();
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<(std::is_arithmetic_v<S> || std::is_same_v<S, T>), int> = 0>
inline arr<T,N> operator-(const arr<T,N>& a, S s) {
    arr<T,N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() - static_cast<T>(s)).matrix();
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<(std::is_arithmetic_v<S> || std::is_same_v<S, T>), int> = 0>
inline arr<T,N> operator*(const arr<T,N>& a, S s) {
    arr<T,N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() * static_cast<T>(s)).matrix();
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<(std::is_arithmetic_v<S> || std::is_same_v<S, T>), int> = 0>
inline arr<T,N> operator/(const arr<T,N>& a, S s) {
    arr<T,N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() / static_cast<T>(s)).matrix();
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}

// Scalar on the LEFT.  ``std::is_arithmetic_v<S>`` excluded the COMPLEX
// scalar, and Fortran's array-expression rules make `s * array` ordinary —
// LAPACK's `A(KWTOP:KWBOT,KWTOP-1) = A(KWTOP,KWTOP-1)*CONJG(QC(1,1:JW-ND))`
// (claqz2) multiplies a COMPLEX scalar by a complex array, and the only
// candidate was the plain `T*T` one:
//
//   claqz2.cpp:185: error: no match for 'operator*' (operand types are
//     'f2c_c8' and 'f2c::arr<f2c_c8, 1>')
//
// `is_arithmetic_v<S> || is_same_v<S, T>` admits the same-type scalar
// (f2c_c8/f2c_c16) while still refusing an unrelated type.
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>
                          || std::is_same_v<S, T>, int> = 0>
inline arr<T,N> operator+(S s, const arr<T,N>& a) { return a + static_cast<T>(s); }
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>
                          || std::is_same_v<S, T>, int> = 0>
inline arr<T,N> operator*(S s, const arr<T,N>& a) { return a * static_cast<T>(s); }

// Comparison operators return arr<f2c_l4, N> (arithmetic element types only)
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<f2c_l4, N> operator>(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_l4, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array()
              > Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()).array())
              .template cast<f2c_l4>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<f2c_l4, N> operator<(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_l4, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array()
              < Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()).array())
              .template cast<f2c_l4>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<f2c_l4, N> operator>=(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_l4, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array()
              >= Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()).array())
              .template cast<f2c_l4>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<f2c_l4, N> operator<=(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_l4, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array()
              <= Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()).array())
              .template cast<f2c_l4>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<f2c_l4, N> operator==(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_l4, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array()
              == Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()).array())
              .template cast<f2c_l4>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<f2c_l4, N> operator!=(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_l4, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array()
              != Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()).array())
              .template cast<f2c_l4>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}

// Scalar comparison (arithmetic element types only)
template<typename T, int N, typename S,
         std::enable_if_t<_is_eigen_type_v<T> && std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_l4, N> operator>(const arr<T,N>& a, S s) {
    arr<f2c_l4, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() > static_cast<T>(s))
              .template cast<f2c_l4>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_l4, N> operator<(const arr<T,N>& a, S s) {
    arr<f2c_l4, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() < static_cast<T>(s))
              .template cast<f2c_l4>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_l4, N> operator>(S s, const arr<T,N>& a) { return a < static_cast<T>(s); }
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_l4, N> operator<(S s, const arr<T,N>& a) { return a > static_cast<T>(s); }

template<typename T, int N, typename S,
         std::enable_if_t<_is_eigen_type_v<T> && std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_l4, N> operator>=(const arr<T,N>& a, S s) {
    arr<f2c_l4, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() >= static_cast<T>(s))
              .template cast<f2c_l4>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<_is_eigen_type_v<T> && std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_l4, N> operator<=(const arr<T,N>& a, S s) {
    arr<f2c_l4, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() <= static_cast<T>(s))
              .template cast<f2c_l4>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<_is_eigen_type_v<T> && std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_l4, N> operator==(const arr<T,N>& a, S s) {
    arr<f2c_l4, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() == static_cast<T>(s))
              .template cast<f2c_l4>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<_is_eigen_type_v<T> && std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_l4, N> operator!=(const arr<T,N>& a, S s) {
    arr<f2c_l4, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() != static_cast<T>(s))
              .template cast<f2c_l4>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); r._p = r._data.data(); return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_l4, N> operator>=(S s, const arr<T,N>& a) { return a <= static_cast<T>(s); }
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_l4, N> operator<=(S s, const arr<T,N>& a) { return a >= static_cast<T>(s); }
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_l4, N> operator==(S s, const arr<T,N>& a) { return a == static_cast<T>(s); }
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_l4, N> operator!=(S s, const arr<T,N>& a) { return a != static_cast<T>(s); }

// ── Vector subscript: gather elements at positions from idx array ──
// Fortran: a(idx) where idx = [2, 5, 8] → returns elements at 2, 5, 8
template<typename T, int N>
inline arr<T, 1> vector_subscript(const arr<T, N>& a, const arr<f2c_i4, 1>& idx) {
    arr<T, 1> result(static_cast<int>(idx.size()));
    for (int i = 1; i <= (int)idx.size(); ++i) {
        result(i) = a(idx(i));
    }
    return result;
}
// An 8-byte index array (the file's default INTEGER under -i8, or an
// explicit INTEGER*8): same gather, reading the wider index type.
template<typename T, int N>
inline arr<T, 1> vector_subscript(const arr<T, N>& a, const arr<f2c_i8, 1>& idx) {
    arr<T, 1> result(static_cast<int>(idx.size()));
    for (int i = 1; i <= (int)idx.size(); ++i) {
        result(i) = a(static_cast<int>(idx(i)));
    }
    return result;
}

// ── Convenience aliases ──
template<typename T> using arr1d_v2 = arr<T, 1>;
template<typename T> using arr2d_v2 = arr<T, 2>;
template<typename T> using arr3d_v2 = arr<T, 3>;

// ── ASSOCIATED intrinsic for f2c::arr ──
// Returns true if arr has allocated storage (capacity > 0)
template<typename T, int N>
inline f2c_l4 associated(const arr<T, N>& a) {
    return f2c_l4(a.capacity() > 0 ? -1 : 0);
}

// ── ALLOCATED intrinsic for f2c::arr ──
// Same storage test as ASSOCIATED: an owning arr is allocated exactly when it
// holds elements (capacity > 0).  Mirrors Fortran ALLOCATED on an ALLOCATABLE
// array: false right after declaration, true after ALLOCATE (.resize).
template<typename T, int N>
inline f2c_l4 allocated(const arr<T, N>& a) {
    return f2c_l4(a.capacity() > 0 ? -1 : 0);
}

// ── EQUIVALENCE: wire a non-owning view into an owning array ──
template<typename T>
inline void equivalence(arr<T, 1>& view, arr<T, 1>& source, int start_elem, int count) {
    view.set_ptr(source.data() + (start_elem - 1), std::array<int, 1>{count});
}
template<typename T>
inline void equivalence(arr<T, 1>& view, arr<T, 1>& source, int start_elem) {
    view.set_ptr(source.data() + (start_elem - 1));
}

// ── Slice of a raw C array (fixed-size derived-type member) ──
// The fixed-size member ``T member[N]`` has no .slice(); a Fortran section
// ``member(lo:hi)`` becomes a slice over the raw storage.  step == 1 wraps
// a non-owning view (writes through it land in the member's memory);
// strided sections copy into an owning 1D array (Fortran section value
// semantics; a strided write target has no writable view).  ``lb`` is the
// Fortran lower bound (``dimension(0:9)`` → 0), matching the multi-dim
// helper and the scalar-subscript path.
template<typename T>
inline arr<T, 1> raw_array_slice(T* base, int lo, int hi, int step = 1,
                                 int lb = 1) {
    // Direction-aware 1-D section (audit round 14 F1): a negative step is a
    // legal Fortran DESCENDING read (a(9:1:-2) → 9 7 5 3 1) and walks from
    // lo DOWN to hi.  Only a wrong-direction section is EMPTY — lo > hi under
    // a positive step (a(1:0), legal) or lo < hi under a negative step
    // (a(1:9:-2), legal empty) — mirroring arr::slice_stride.  step == 0 is
    // illegal Fortran but must not divide by zero.  step == 1 keeps the
    // contiguous non-owning view fast path (writes through it reach the
    // caller's storage).  ``step`` is a runtime int, so the walk bound is a
    // per-iteration ternary — the compiler hoists the loop-invariant sign.
    if (step == 0) return arr<T, 1>(0);    // degenerate stride — no elements
    int cnt;
    if (step > 0) {
        if (lo > hi) return arr<T, 1>(0);  // ascending, empty — legal Fortran
        cnt = (hi - lo) / step + 1;
    } else {
        if (lo < hi) return arr<T, 1>(0);  // descending, empty — legal Fortran
        cnt = (lo - hi) / (-step) + 1;
    }
    if (step == 1) {
        return arr<T, 1>(base + (lo - lb), std::array<int, 1>{cnt});
    }
    arr<T, 1> result(cnt);
    int out = 0;
    for (int i = lo; step > 0 ? i <= hi : i >= hi; i += step) {
        result(++out) = base[i - lb];
    }
    return result;
}

// ── Multi-dim slice of a raw C array (flat column-major storage) ──
// A USE-imported external-module explicit-shape array is a bare C array
// ``extern T F2C_ABI_MODULE(mod, name)[N]`` — it has no ``.slice()``/``.row()``
// (those are ``f2c::arr`` members).  A Fortran section ``a(i, :)`` /
// ``a(1:2, 3:4)`` over such storage becomes a flattened 1D value over the
// raw storage, mirroring ``f2c::arr<T, N>::slice`` (column-major traversal).
// ``extents``/``lo``/``hi`` are per-dimension 1-based lists; ``lb`` are the
// per-dimension Fortran lower bounds (``dimension(0:9)`` → lb=0), used to
// compute the flat offset exactly like the scalar-subscript path.
//
// All three entry points share one column-major traversal core
// (``_raw_section_walk``): reading materializes an ``arr<T, 1>`` value,
// writing either copies a 1D value in or broadcasts a scalar (Fortran
// section-assignment semantics).  An empty section visits nothing: legal
// Fortran ``a(1:0)`` under an ascending stride and ``a(9:1)`` under a
// descending stride both yield zero elements.  ``step`` (per-dimension,
// default 1) selects strided sections ``a(1:5:2)`` (ascending) or
// ``a(5:1:-2)`` (descending, negative step); the odometer rolls in the
// stride's own direction.  Strided sections written through
// ``raw_array_slice_write`` distribute one source element per visited
// position, in walk order.  A contiguous section (all stride-1, one flat run —
// e.g. a column slice ``a(:, k)``) returns a NON-OWNING view over the raw
// storage so writes through it (INTENT(OUT) call actuals) land in the
// caller's array; a non-contiguous section copies — the compiler
// pack/unpack of a discontiguous actual.  Both rules match arr::slice.
template<typename T, typename Fn>
inline void _raw_section_walk(T* base, std::initializer_list<int> extents,
                              std::initializer_list<int> lb,
                              std::initializer_list<int> lo,
                              std::initializer_list<int> hi,
                              std::initializer_list<int> step, Fn&& fn) {
    int n = static_cast<int>(extents.size());
    // Per-dimension state on fixed arrays (cap 8, above Fortran's max rank
    // of 7): rank is a runtime property of the section, but the arrays are
    // small and stack-resident — avoiding per-call std::vector heap
    // allocation in element hot loops.
    int e[8], b[8], l[8], h[8], s[8], idx[8];
    for (int i = 0; i < 8; ++i) { e[i] = b[i] = l[i] = h[i] = s[i] = idx[i] = 0; }
    for (int i = 0; i < 8 && i < n; ++i) { e[i] = b[i] = l[i] = h[i] = s[i] = 1; idx[i] = 0; }
    int k = 0; for (int v : extents) { if (k < n && k < 8) e[k] = v; ++k; }
    k = 0; for (int v : lb) { if (k < n && k < 8) b[k] = v; ++k; }
    k = 0; for (int v : lo) { if (k < n && k < 8) l[k] = v; ++k; }
    k = 0; for (int v : hi) { if (k < n && k < 8) h[k] = v; ++k; }
    k = 0; for (int v : step) { if (k < n && k < 8) s[k] = v; ++k; }
    // Reverted to the round-10 ASCENDING-ONLY core (audit round 11 C-2's
    // negative-step support was moved OUT of this shared hot walker — see the
    // step-taking raw_array_slice_write overloads, which handle a descending
    // stride with a dedicated local walker).  This function runs inside
    // element loops across MYSTRAN's MITC kernels; any added sign-dispatch or
    // second-loop structure measurably regressed the corpus (48.5s → 54.4s,
    // CPU-time A/B) even when the ascending code path was textually identical
    // — a codegen/inlining interaction at scale.  Keep this the exact
    // original single-tight-loop shape.
    for (int d = 0; d < n; ++d) {
        if (l[d] > h[d]) return;   // empty section a(1:0) — legal Fortran
        idx[d] = l[d];
    }
    while (true) {
        int flat = 0, mult = 1;
        for (int d = 0; d < n; ++d) { flat += (idx[d] - b[d]) * mult; mult *= e[d]; }
        fn(base[flat]);
        int d = 0;
        while (d < n && (idx[d] += s[d]) > h[d]) { idx[d] = l[d]; ++d; }
        if (d >= n) break;
    }
}

// Descending-capable section walk (audit round 11 C-2).  Kept SEPARATE from
// the hot ascending-only ``_raw_section_walk`` above: this one is only
// reached by the step-taking ``raw_array_slice_write`` overloads when a
// negative stride is actually present (a Fortran descending section write
// like ``c(1, 9:1:-2, 2) = (/1,2,3,4,5/)``) — rare, never the MYSTRAN MITC
// element-loop path.  Odometers roll in the stride's own direction: ascending
// dims overflow past hi, descending dims underflow past hi.
template<typename T, typename Fn>
inline void _raw_section_walk_desc(T* base, std::initializer_list<int> extents,
                                   std::initializer_list<int> lb,
                                   std::initializer_list<int> lo,
                                   std::initializer_list<int> hi,
                                   std::initializer_list<int> step, Fn&& fn) {
    int n = static_cast<int>(extents.size());
    int e[8], b[8], l[8], h[8], s[8], idx[8];
    for (int i = 0; i < 8; ++i) { e[i] = b[i] = l[i] = h[i] = s[i] = idx[i] = 0; }
    for (int i = 0; i < 8 && i < n; ++i) { e[i] = b[i] = l[i] = h[i] = s[i] = 1; idx[i] = 0; }
    int k = 0; for (int v : extents) { if (k < n && k < 8) e[k] = v; ++k; }
    k = 0; for (int v : lb) { if (k < n && k < 8) b[k] = v; ++k; }
    k = 0; for (int v : lo) { if (k < n && k < 8) l[k] = v; ++k; }
    k = 0; for (int v : hi) { if (k < n && k < 8) h[k] = v; ++k; }
    k = 0; for (int v : step) { if (k < n && k < 8) s[k] = v; ++k; }
    for (int d = 0; d < n; ++d) {
        if (s[d] == 0) return;                 // degenerate stride — no elements
        if (s[d] > 0 && l[d] > h[d]) return;   // ascending, empty
        if (s[d] < 0 && l[d] < h[d]) return;   // descending, empty
        idx[d] = l[d];
    }
    while (true) {
        int flat = 0, mult = 1;
        for (int d = 0; d < n; ++d) { flat += (idx[d] - b[d]) * mult; mult *= e[d]; }
        fn(base[flat]);
        int d = 0;
        while (d < n) {
            idx[d] += s[d];
            bool over = (s[d] > 0) ? (idx[d] > h[d]) : (idx[d] < h[d]);
            if (!over) break;
            idx[d] = l[d];
            ++d;
        }
        if (d >= n) break;
    }
}

// True if any per-dimension stride is negative — the step-taking write
// overloads dispatch to ``_raw_section_walk_desc`` when so (descending write),
// else to the fast ascending ``_raw_section_walk``.
inline bool _section_has_descending(std::initializer_list<int> step) {
    for (int v : step) if (v < 0) return true;
    return false;
}

template<typename T>
inline arr<T, 1> raw_array_slice(T* base, std::initializer_list<int> extents,
                                 std::initializer_list<int> lb,
                                 std::initializer_list<int> lo,
                                 std::initializer_list<int> hi,
                                 std::initializer_list<int> step = {1}) {
    int n = static_cast<int>(extents.size());
    // Normalize per-dimension lists (missing step → 1), mirroring
    // _raw_section_walk's defaulting.  Fixed-size arrays instead of
    // std::vector: this runs inside element loops (a MYSTRAN deck invokes
    // raw_array_slice ~6×/element), and per-call vector heap allocations
    // dominated perf as ~13% malloc/free.
    int e[8], b[8], l[8], h[8], s[8];
    for (int i = 0; i < 8; ++i) { e[i] = b[i] = l[i] = h[i] = s[i] = 1; }
    int k = 0; for (int v : extents) { if (k < n && k < 8) e[k] = v; ++k; }
    k = 0; for (int v : lb) { if (k < n && k < 8) b[k] = v; ++k; }
    k = 0; for (int v : lo) { if (k < n && k < 8) l[k] = v; ++k; }
    k = 0; for (int v : hi) { if (k < n && k < 8) h[k] = v; ++k; }
    k = 0; for (int v : step) { if (k < n && k < 8) s[k] = v; ++k; }
    // Contiguous section (all stride-1, one flat run of the storage — e.g.
    // a column slice ``a(:, k)`` of an explicit-shape array): return a
    // non-owning view so a write-through actual (an INTENT(OUT) argument,
    // a slice-assignment LHS) lands in the caller's storage — the same
    // rule as f2c::arr::slice.  Non-contiguous sections (multi-column +
    // partial rows, strided) keep the owning copy — the compiler pack of
    // a discontiguous actual.
    if (_slice_contiguous(n, l, h, s, e, b)) {
        long long start_flat = 0, stride = 1, cnt = 1;
        for (int d = 0; d < n; ++d) {
            start_flat += (long long)(l[d] - b[d]) * stride;
            cnt *= (long long)(h[d] - l[d] + 1);
            stride *= e[d];
        }
        return arr<T, 1>(base + start_flat, (int)cnt);
    }
    // Descending read (audit round 14 F1): a negative stride in any dim
    // dispatches to the descending-capable _raw_section_walk_desc with a
    // direction-aware element count — the read-side sibling of the write
    // overloads' dispatch below.  The pure-ascending path keeps the exact
    // original count + fast _raw_section_walk core (this wrapper runs inside
    // element loops; only the shared walker's untouched shape matters).
    if (_section_has_descending(step)) {
        int cnt = 1;
        for (int d = 0; d < n; ++d) {
            int c;
            if (s[d] == 0) c = 0;                       // degenerate stride
            else if (s[d] > 0)
                c = (l[d] <= h[d]) ? (h[d] - l[d]) / s[d] + 1 : 0;  // ascending
            else
                c = (l[d] >= h[d]) ? (l[d] - h[d]) / (-s[d]) + 1 : 0;  // descending
            cnt *= c;
        }
        if (cnt == 0) return arr<T, 1>(0);   // empty section — legal Fortran
        arr<T, 1> result(cnt);
        int out = 0;
        _raw_section_walk_desc(base, extents, lb, lo, hi, step,
                               [&](T& v) { result(++out) = v; });
        return result;
    }
    int cnt = 1;
    for (int d = 0; d < n; ++d) {
        int c = (h[d] - l[d]) / (s[d] > 0 ? s[d] : 1) + 1;
        if (c < 0) c = 0;   // empty section a(1:0) — legal Fortran
        cnt *= c;
    }
    arr<T, 1> result(cnt);
    int out = 0;
    _raw_section_walk(base, extents, lb, lo, hi, step,
                      [&](T& v) { result(++out) = v; });
    return result;
}

template<typename T>
inline void raw_array_slice_write(T* base, std::initializer_list<int> extents,
                                  std::initializer_list<int> lb,
                                  std::initializer_list<int> lo,
                                  std::initializer_list<int> hi,
                                  const arr<T, 1>& src) {
    int out = 0;
    std::initializer_list<int> ones{1};
    _raw_section_walk(base, extents, lb, lo, hi, ones,
                      [&](T& v) { v = src(++out); });
}
// Strided section source (a stepped single-range write like
// ``c(1, 1:9:2, 2) = (/1,2,3,4,5/)``): threads the per-dim step list so the
// column-major walk visits every `step`th element of the ranged dim.  A
// NEGATIVE step (descending write, ``c(1, 9:1:-2, 2) = ...``) dispatches to
// the separate ``_raw_section_walk_desc`` so the shared ascending-only walker
// stays the untouched fast core (audit round 11 C-2 / round-11 perf revert).
template<typename T>
inline void raw_array_slice_write(T* base, std::initializer_list<int> extents,
                                  std::initializer_list<int> lb,
                                  std::initializer_list<int> lo,
                                  std::initializer_list<int> hi,
                                  std::initializer_list<int> step,
                                  const arr<T, 1>& src) {
    int out = 0;
    if (_section_has_descending(step)) {
        _raw_section_walk_desc(base, extents, lb, lo, hi, step,
                               [&](T& v) { v = src(++out); });
    } else {
        _raw_section_walk(base, extents, lb, lo, hi, step,
                          [&](T& v) { v = src(++out); });
    }
}
// Strided section + initializer-list source.
template<typename T>
inline void raw_array_slice_write(T* base, std::initializer_list<int> extents,
                                  std::initializer_list<int> lb,
                                  std::initializer_list<int> lo,
                                  std::initializer_list<int> hi,
                                  std::initializer_list<int> step,
                                  std::initializer_list<T> il) {
    arr<T, 1> src(il);
    int out = 0;
    if (_section_has_descending(step)) {
        _raw_section_walk_desc(base, extents, lb, lo, hi, step,
                               [&](T& v) { v = src(++out); });
    } else {
        _raw_section_walk(base, extents, lb, lo, hi, step,
                          [&](T& v) { v = src(++out); });
    }
}
template<typename T, typename S>
inline void raw_array_slice_write(T* base, std::initializer_list<int> extents,
                                  std::initializer_list<int> lb,
                                  std::initializer_list<int> lo,
                                  std::initializer_list<int> hi,
                                  S val) {
    std::initializer_list<int> ones{1};
    _raw_section_walk(base, extents, lb, lo, hi, ones,
                      [&](T& v) { v = static_cast<T>(val); });
}
// Scalar RHS with an EXPLICIT stride (``tbl(9:1:-2) = 0.0d0`` on a bare
// external-module array).  The 5-argument overload above hard-codes a stride
// of 1, which walks the whole span; a stepped section must visit only the
// stepped positions.  Same shape as the step-taking arr / initializer-list
// overloads, so all three section sources agree on what a stride means.
//
// Routes to ``_raw_section_walk_desc``, NOT ``_raw_section_walk``: the plain
// walker is deliberately ascending-only (see its own comment — the hot MITC
// path must stay a single tight loop), so a descending stride there yields
// ``l[0] > h[0]`` and writes NOTHING.  The _desc walker rolls each dimension's
// odometer in that dimension's own stride direction, which is what the two
// sibling step-taking overloads already use for this exact case.
template<typename T, typename S>
inline void raw_array_slice_write(T* base, std::initializer_list<int> extents,
                                  std::initializer_list<int> lb,
                                  std::initializer_list<int> lo,
                                  std::initializer_list<int> hi,
                                  std::initializer_list<int> step,
                                  S val) {
    _raw_section_walk_desc(base, extents, lb, lo, hi, step,
                           [&](T& v) { v = static_cast<T>(val); });
}
// Initializer-list source: an array-constructor RHS distributed over the
// section positionally (Fortran ``c(1, 1:5, 2) = (/1,2,3,4,5/)`` — a strided
// line on a rank>=3 target).  Builds a temporary 1-D arr so the same
// _raw_section_walk distributes one element per section position.
template<typename T>
inline void raw_array_slice_write(T* base, std::initializer_list<int> extents,
                                  std::initializer_list<int> lb,
                                  std::initializer_list<int> lo,
                                  std::initializer_list<int> hi,
                                  std::initializer_list<T> il) {
    arr<T, 1> src(il);
    int out = 0;
    std::initializer_list<int> ones{1};
    _raw_section_walk(base, extents, lb, lo, hi, ones,
                      [&](T& v) { v = src(++out); });
}

// ── fixed_arr: inline-storage fixed-size array for SAVE locals ──
// A file-static f2c::arr stores its data in a heap Eigen::Matrix, so for a
// static object g++ cannot keep the data pointer in registers (a store could
// modify the object) — every element access reloads the object's members.
// Measured 13.2G vs 3.45G instr on the NASTRAN scattered-access pattern
// (3.8x).  fixed_arr stores elements INLINE (std::array member) so the base
// is compile-time known → plain-C speed.  Mirrors the f2c::arr surface
// generated code uses on SAVE arrays.  NOT for views/COMMON-overlay arrays
// (those need f2c::arr's _view_ptr/Eigen owning) — only for fixed-size owning
// file-scope SAVE locals.
template<typename T, int N>
struct fixed_arr {
    std::array<T, N> _d{};
    std::array<int, 1> _lb = {1};
    fixed_arr() = default;
    explicit fixed_arr(int) {}
    fixed_arr(std::initializer_list<T> il) { int i = 0; for (auto v : il) if (i < N) _d[i++] = v; }
    T& operator()(int i) { return _d[i - _lb[0]]; }
    const T& operator()(int i) const { return _d[i - _lb[0]]; }
    T& operator[](int i) { return _d[i]; }
    const T& operator[](int i) const { return _d[i]; }
    T* data() { return _d.data(); }
    const T* data() const { return _d.data(); }
    size_t size() const { return N; }
    int capacity() const { return N; }
    void setConstant(const T& v) { _d.fill(v); }
    void fill(const T& v) { _d.fill(v); }
    fixed_arr& operator=(const T& v) { _d.fill(v); return *this; }
    fixed_arr& operator=(const fixed_arr& o) { _d = o._d; return *this; }
};

} // namespace f2c
