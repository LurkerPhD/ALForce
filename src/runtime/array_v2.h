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

// ── Trait: types compatible with Eigen storage ────────────────
template<typename T>
constexpr bool _is_eigen_type_v = std::is_arithmetic_v<T> ||
    std::is_same_v<T, f2c_complex> || std::is_same_v<T, f2c_dcomplex> ||
    std::is_same_v<T, f2c_logical>;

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

// ═══════════════════════════════════════════════════════════════
//  arr<T, N> — unified Fortran array (owning or non-owning view)
//
// Uses Eigen::Matrix for arithmetic element types (optimized
// vector math), std::vector for non-arithmetic types (e.g.
// f2c::fstring<N>) so all arrays use the same arr interface.
// ═══════════════════════════════════════════════════════════════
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
    std::array<int, N> _dims = {};
    std::array<int, N> _lb = {};

    // ── Constructors ──
    arr() { _lb.fill(1); }
    arr(const arr&) = default;
    arr(arr&&) = default;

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
        return *this;
    }

    // Owning: construct with dimensions, zero-initialized
    explicit arr(std::array<int, N> dims) : _dims(dims) {
        int s = 1; for (auto d : dims) s *= d;
        _data.resize(s);
        _lb.fill(1);
        if constexpr (_is_arithmetic_elem) _data.setZero();
        else std::fill(_data.begin(), _data.end(), T{});
    }

    // Owning: construct with dimensions + lower bounds (Fortran non-1
    // lower-bound array, e.g. a temporary materializing an array-valued
    // function result declared ``REAL :: F(-1:1)``).  Element addressing is
    // 1-based-with-_lb (operator() subtracts _lb), so the caller index maps
    // to the same storage slot the Fortran callee wrote via its descriptor.
    arr(std::array<int, N> dims, std::array<int, N> lb) : _dims(dims), _lb(lb) {
        int s = 1; for (auto d : dims) s *= d;
        _data.resize(s);
        if constexpr (_is_arithmetic_elem) _data.setZero();
        else std::fill(_data.begin(), _data.end(), T{});
    }

    // Owning: variadic dimension constructor
    template<typename... D, std::enable_if_t<(sizeof...(D) == N) && (std::is_integral_v<D> && ...), int> = 0>
    explicit arr(D... dims) : _dims{static_cast<int>(dims)...} {
        int s = 1; for (auto d : _dims) s *= d;
        _data.resize(s);
        _lb.fill(1);
        if constexpr (_is_arithmetic_elem) _data.setZero();
        else std::fill(_data.begin(), _data.end(), T{});
    }

    // Fill constructor: create 1D array of given size, fill all elements with val
    // Constrained to N==1 so multi-dim variadic constructor is not shadowed.
    template<typename U = T, std::enable_if_t<_is_eigen_type_v<U> && N == 1, int> = 0>
    arr(int d1, U fill_val) : _dims{d1} {
        int s = d1;
        _data.resize(s);
        _lb.fill(1);
        _data.setConstant(fill_val);
    }
    template<typename U = T, std::enable_if_t<!_is_eigen_type_v<U> && N == 1, int> = 0>
    arr(int d1, const U& fill_val) : _dims{d1} {
        int s = d1;
        _data.resize(s);
        _lb.fill(1);
        std::fill(_data.begin(), _data.end(), fill_val);
    }

    // Initializer-list constructor (1D)
    arr(std::initializer_list<T> il) : _dims{static_cast<int>(il.size())} {
        _lb.fill(1);
        _data.resize(il.size());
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
        if constexpr (_is_arithmetic_elem) _data.setZero();
        else std::fill(_data.begin(), _data.end(), T{});
        std::copy(il.begin(), il.end(), _data.data());
    }

    // Owning: construct from const pointer + dims (copies data)
    arr(const T* src, std::array<int, N> dims) : _dims(dims) {
        int s = 1; for (auto d : dims) s *= d;
        _data.resize(s);
        std::copy(src, src + s, _data.data());
        _lb.fill(1);
    }

    // Non-owning: construct from non-const pointer + dims (view, no copy)
    arr(T* src, std::array<int, N> dims)
        : _view_ptr(src), _dims(dims) { _lb.fill(1); }

    // Non-owning 1D view over a raw C array section: arr(base + lo - 1, cnt)
    // — used for fixed-size derived-type member sections (Fortran
    // ``member(lo:hi)`` where the member is ``T member[N]``, which has no
    // .slice()).  Writes through the view land in the member's storage.
    template<int M = N, std::enable_if_t<M == 1, int> = 0>
    arr(T* src, int cnt) : _view_ptr(src), _dims{cnt} { _lb.fill(1); }

    // Non-owning: construct from pointer + dims + lower bounds (view, no copy)
    arr(T* src, std::array<int, N> dims, std::array<int, N> lb)
        : _view_ptr(src), _dims(dims), _lb(lb) {}

    // Move from storage (owning)
    arr(Storage&& data, std::array<int, N> dims)
        : _data(std::move(data)), _dims(dims) { _lb.fill(1); }

    // ── Ownership query ──
    bool _is_view() const { return _view_ptr != nullptr; }

    // ── 1-based Fortran indexing (also provides flat access for any ND) ──
    // A view is a window over real memory (COMMON buffer, actual argument
    // storage): Fortran compilers without bounds checking treat an
    // out-of-range index as a plain memory access, so a negative index reads
    // the adjacent memory (e.g. the preceding COMMON variable) exactly like
    // the original program.  Only the owning storage keeps the negative-index
    // sink: reading before an Eigen buffer is genuine UB that cannot be made
    // reproducible, so it stays a safe zero.
    T& operator()(int i) {
        int _idx = i - _lb[0];
        if (_is_view()) return _view_ptr[_idx];
        if (_idx < 0) { static T _sink{}; return _sink; }
        return _data.data()[_idx];
    }
    const T& operator()(int i) const {
        int _idx = i - _lb[0];
        if (_is_view()) return _view_ptr[_idx];
        if (_idx < 0) { static T _sink{}; return _sink; }
        return _data.data()[_idx];
    }

    T& operator()(int i, int j) {
        static_assert(N == 2, "2-arg call requires 2D array");
        int _idx = (j - _lb[1]) * _dims[0] + (i - _lb[0]);
        if (_is_view()) return _view_ptr[_idx];
        return _data.data()[_idx];
    }
    const T& operator()(int i, int j) const {
        static_assert(N == 2, "2-arg call requires 2D array");
        int _idx = (j - _lb[1]) * _dims[0] + (i - _lb[0]);
        if (_is_view()) return _view_ptr[_idx];
        return _data.data()[_idx];
    }

    T& operator()(int i, int j, int k) {
        static_assert(N == 3, "3-arg call requires 3D array");
        int _idx = ((k - _lb[2]) * _dims[1] + (j - _lb[1])) * _dims[0] + (i - _lb[0]);
        if (_is_view()) return _view_ptr[_idx];
        return _data.data()[_idx];
    }
    const T& operator()(int i, int j, int k) const {
        static_assert(N == 3, "3-arg call requires 3D array");
        int _idx = ((k - _lb[2]) * _dims[1] + (j - _lb[1])) * _dims[0] + (i - _lb[0]);
        if (_is_view()) return _view_ptr[_idx];
        return _data.data()[_idx];
    }

    T& operator()(int i, int j, int k, int l) {
        static_assert(N == 4, "4-arg call requires 4D array");
        int _idx = (((l - _lb[3]) * _dims[2] + (k - _lb[2])) * _dims[1] + (j - _lb[1])) * _dims[0] + (i - _lb[0]);
        if (_is_view()) return _view_ptr[_idx];
        return _data.data()[_idx];
    }
    const T& operator()(int i, int j, int k, int l) const {
        static_assert(N == 4, "4-arg call requires 4D array");
        int _idx = (((l - _lb[3]) * _dims[2] + (k - _lb[2])) * _dims[1] + (j - _lb[1])) * _dims[0] + (i - _lb[0]);
        if (_is_view()) return _view_ptr[_idx];
        return _data.data()[_idx];
    }

    T& operator()(int i, int j, int k, int l, int m) {
        static_assert(N == 5, "5-arg call requires 5D array");
        int _idx = ((((m - _lb[4]) * _dims[3] + (l - _lb[3])) * _dims[2] + (k - _lb[2])) * _dims[1] + (j - _lb[1])) * _dims[0] + (i - _lb[0]);
        if (_is_view()) return _view_ptr[_idx];
        return _data.data()[_idx];
    }
    const T& operator()(int i, int j, int k, int l, int m) const {
        static_assert(N == 5, "5-arg call requires 5D array");
        int _idx = ((((m - _lb[4]) * _dims[3] + (l - _lb[3])) * _dims[2] + (k - _lb[2])) * _dims[1] + (j - _lb[1])) * _dims[0] + (i - _lb[0]);
        if (_is_view()) return _view_ptr[_idx];
        return _data.data()[_idx];
    }

    T& operator()(int i, int j, int k, int l, int m, int n) {
        static_assert(N == 6, "6-arg call requires 6D array");
        int _idx = (((((n - _lb[5]) * _dims[4] + (m - _lb[4])) * _dims[3] + (l - _lb[3])) * _dims[2] + (k - _lb[2])) * _dims[1] + (j - _lb[1])) * _dims[0] + (i - _lb[0]);
        if (_is_view()) return _view_ptr[_idx];
        return _data.data()[_idx];
    }
    const T& operator()(int i, int j, int k, int l, int m, int n) const {
        static_assert(N == 6, "6-arg call requires 6D array");
        int _idx = (((((n - _lb[5]) * _dims[4] + (m - _lb[4])) * _dims[3] + (l - _lb[3])) * _dims[2] + (k - _lb[2])) * _dims[1] + (j - _lb[1])) * _dims[0] + (i - _lb[0]);
        if (_is_view()) return _view_ptr[_idx];
        return _data.data()[_idx];
    }

    // 0-based flat access (DEPRECATED — use operator() instead)
    T& operator[](int i) { return _is_view() ? _view_ptr[i] : _data.data()[i]; }
    const T& operator[](int i) const { return _is_view() ? _view_ptr[i] : _data.data()[i]; }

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

    // Scalar assignment (copies value to all elements)
    template<typename U = T, std::enable_if_t<_is_eigen_type_v<U>, int> = 0>
    void operator=(U val) {
        if (_is_view()) { for (int i = 0; i < capacity(); i++) _view_ptr[i] = val; }
        else { _data.setConstant(val); }
    }
    // Non-arithmetic scalar assignment (e.g. f2c::fstring<N>)
    template<typename U = T, std::enable_if_t<!_is_eigen_type_v<U>, int> = 0>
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
    const T* data() const { return _is_view() ? _view_ptr : _data.data(); }
    T* data() { return _is_view() ? _view_ptr : _data.data(); }

    // ── View pointer rebind (Cray pointer support) ──
    // Update view pointer + dimensions to point to new memory.
    // The array remains a non-owning view after this call.
    void set_ptr(T* src, std::array<int, N> dims) {
        _view_ptr = src;
        _dims = dims;
        _lb.fill(1);
    }

    // Overload: update view pointer only, keep existing dimensions.
    void set_ptr(T* src) {
        _view_ptr = src;
    }

    // ── Resize (owning only) ──
    int resize(int n) {
        if (_is_view()) return 1;
        try { _data.resize(n); _dims[0] = n; return 0; }
        catch (...) { return 1; }
    }
    template<int M = N, std::enable_if_t<M == 2, int> = 0>
    int resize(int d1, int d2) {
        if (_is_view()) return 1;
        try { _data.resize(d1 * d2); _dims = {d1, d2}; return 0; }
        catch (...) { return 1; }
    }
    template<int M = N, std::enable_if_t<M == 3, int> = 0>
    int resize(int d1, int d2, int d3) {
        if (_is_view()) return 1;
        try { _data.resize(d1 * d2 * d3); _dims = {d1, d2, d3}; return 0; }
        catch (...) { return 1; }
    }
    void clear() { if (!_is_view()) { _data.resize(0); _dims.fill(0); } }

    // Fortran NULLIFY: disassociate pointer (view or owning)
    void deallocate() { clear(); }
    void nullify() {
        _view_ptr = nullptr;
        _dims.fill(0);
        _lb.fill(1);
    }

    // Fortran p => target: bind as non-owning view of another arr's data
    void bind_to(const arr<T, N>& src) {
        _view_ptr = const_cast<T*>(src.data());
        _dims = src._dims;
        _lb.fill(1);
    }
    // Fortran p => a(lo:hi): bind as non-owning view of array slice (1D only)
    template<int M = N, std::enable_if_t<M == 1, int> = 0>
    void bind_slice(arr<T, 1>& src, range r) {
        int idx = r.start - src._lb[0];
        int cnt = r.end - r.start + 1;
        _view_ptr = src.data() + idx;
        _dims = {cnt};
        _lb.fill(1);
    }
    void shrink_to_fit() {}
    void resize_if_needed(int n) { if (!_is_view() && _data.size() != n) _data.resize(n); }

    // ── Multi-dim resize for ALLOCATE(a(5,3,4))
    template<typename... Dims>
    int resize(int first, Dims... rest) {
        if (_is_view()) return 1;
        try {
            int dims[] = {first, static_cast<int>(rest)...};
            int s = 1;
            for (size_t i = 0; i < sizeof...(rest) + 1; ++i) s *= dims[i];
            _data.resize(s);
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
        int size() const { return _count; }
        int capacity() const { return _count; }
        T* data() { return _col_start; }
        const T* data() const { return _col_start; }
        T& operator[](int i) { return _col_start[i]; }
        const T& operator[](int i) const { return _col_start[i]; }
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
        int size() const { return _count; }
        int capacity() const { return _count; }
        T* data() { return _start; }
        const T* data() const { return _start; }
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
    // A section is a contiguous run of the backing store iff its elements
    // in Fortran (column-major) order occupy a consecutive block: the flat
    // distance between first and last element equals the element count,
    // with all ranges stride-1.  Contiguous sections are returned as a
    // non-owning view below — Fortran passes a contiguous array section to
    // an explicit-shape dummy by reference (no copy), so a write through
    // such an actual (e.g. an INTENT(OUT) column slice) must land in the
    // caller's storage, never in a temporary that is discarded after the
    // call.  Non-contiguous sections (multi-column + partial rows, strided)
    // keep the copy — mirroring the compiler pack/unpack of discontiguous
    // actuals (flang ArrayRepacking / gfortran -frepack-arrays).
    template <int R>
    static bool _slice_contiguous(const int (&start)[R], const int (&end)[R],
                                  const int (&step)[R],
                                  const std::array<int, N>& dims,
                                  const std::array<int, N>& lb) {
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

    // Strided 1D slice: arr.slice_stride({1, 10, 3}) → elements 1, 4, 7, 10
    template<int M = N, std::enable_if_t<M == 1, int> = 0>
    arr<T, 1> slice_stride(range r) {
        int s = _range_start(r, 0);
        int e = _range_end(r, 0);
        int cnt = (e - s) / r.step + 1;
        arr<T, 1> result(cnt);
        int out = 0;
        for (int i = s; i <= e; i += r.step) {
            int flat = i - _lb[0];
            result._data[out++] = _is_view() ? _view_ptr[flat] : _data.data()[flat];
        }
        return result;
    }

    // Fixed second-dimension slice: arr.slice({1, 3}, 1) on a 2-D array
    // selects column 1 — Fortran ``A(:,K)`` lowers to this when the second
    // index is a scalar subscript.  Returns a 1-D array (rank reduction);
    // used as an OUTER_PRODUCT/vector operand (MITC8_B: G_CONTRA(:,1)).
    // A single column is a contiguous run of the column-major backing
    // store, so a stride-1 column returns a non-owning view — Fortran
    // passes a contiguous section by reference, so a write through such an
    // actual (e.g. an INTENT(OUT) column slice) must land in the caller's
    // storage, never in a discarded temporary (gap_column_slice_out_arg).
    // Strided columns (A(1:5:2,K)) stay a copy — discontiguous actuals are
    // packed by the compiler (flang ArrayRepacking / gfortran repack).
    template<int M = N, std::enable_if_t<(M >= 2) && (M <= 2), int> = 0>
    arr<T, 1> slice(range r0, int fixed1) {
        int s0 = _range_start(r0, 0), e0 = _range_end(r0, 0);
        int cnt0 = (e0 - s0) / r0.step + 1;
        int j = fixed1 - _lb[1];
        int start_flat = j * _dims[0] + (s0 - _lb[0]);
        if (r0.step == 1) {
            return _contiguous_slice_view(start_flat, cnt0);
        }
        T* base = _is_view() ? _view_ptr : _data.data();
        arr<T, 1> result(cnt0);
        int out = 0;
        for (int i = s0; i <= e0; i += r0.step)
            result(++out) = base[start_flat + (i - s0)];
        return result;
    }

    // Fixed first-dimension slice: arr.slice(1, {1, 3}) on a 2-D array
    // selects row 1 — Fortran ``A(K,:)`` lowers to this when the first
    // index is a scalar subscript.  Returns a 1-D array (rank reduction);
    // mirror of ``slice(range, int)`` for a scalar first index.  A fixed
    // row is discontiguous in column-major storage (elements stride-d1
    // apart), so the result is always a copy, never a non-owning view.
    template<int M = N, std::enable_if_t<(M >= 2) && (M <= 2), int> = 0>
    arr<T, 1> slice(int fixed0, range r1) {
        int s1 = _range_start(r1, 1), e1 = _range_end(r1, 1);
        int cnt1 = (e1 - s1) / r1.step + 1;
        int i = fixed0 - _lb[0];
        T* base = _is_view() ? _view_ptr : _data.data();
        int start_flat = i + (s1 - _lb[1]) * _dims[0];
        arr<T, 1> result(cnt1);
        int out = 0;
        for (int j = s1; j <= e1; j += r1.step)
            result(++out) = base[start_flat + (j - s1) * _dims[0]];
        return result;
    }

    // Multi-dimensional slice: arr.slice({1, 3}, {2, 4})
    // Returns a flat view over the selected region (column-major).
    // For multi-D slices in write context, emit the full array elements
    // that fall within the slice ranges.
    template<int M = N, std::enable_if_t<M >= 2, int> = 0>
    arr<T, 1> slice(range r0, range r1) {
        int s0 = _range_start(r0, 0), e0 = _range_end(r0, 0);
        int s1 = _range_start(r1, 1), e1 = _range_end(r1, 1);
        int cnt0 = (e0 - s0) / r0.step + 1;
        int cnt1 = (e1 - s1) / r1.step + 1;
        // Contiguous section (full row range, or a single column) → non-owning
        // view: Fortran passes it by reference, so writes (INTENT(OUT)/call
        // actuals) must reach the caller's storage, not a discarded temporary.
        const int _starts[2] = {s0, s1}, _ends[2] = {e0, e1},
                  _steps[2] = {r0.step, r1.step};
        if (_slice_contiguous(_starts, _ends, _steps, _dims, _lb)) {
            int start_flat = (s1 - _lb[1]) * _dims[0] + (s0 - _lb[0]);
            return _contiguous_slice_view(start_flat,
                                             (long long)cnt0 * cnt1);
        }
        arr<T, 1> result(cnt0 * cnt1);
        int out_idx = 0;
        for (int j = s1; j <= e1; j += r1.step) {
            for (int i = s0; i <= e0; i += r0.step) {
                int idx = (j - _lb[1]) * _dims[0] + (i - _lb[0]);
                if (_is_view()) {
                    result(++out_idx) = _view_ptr[idx];
                } else {
                    result(++out_idx) = _data.data()[idx];
                }
            }
        }
        return result;
    }

    // 3D slice: arr.slice({1, 3}, {2, 4}, {5, 6})
    // Fixed last-dimension slice: arr.slice({1, 6}, {1, 6*elgp}, K) on a 3-D
    // array selects the 2-D plane at index K — Fortran ``A(:,:,K)`` lowers to
    // this when the last index is a scalar subscript.  Returns a 2-D
    // (non-owning view when contiguous) array, matching the Fortran rank
    // reduction; the generic 3-range overload returns a flat arr<T,1> which
    // would not type-check against arr<T,2> operands (gap_3d_partial_slice /
    // MYSTRAN MITC8_B: B = B + B_1(:,:,POINT) * H_IS(POINT)).
    template<int M = N, std::enable_if_t<(M >= 3) && (M <= 3), int> = 0>
    arr<T, 2> slice(range r0, range r1, int fixed2) {
        int s0 = _range_start(r0, 0), e0 = _range_end(r0, 0);
        int s1 = _range_start(r1, 1), e1 = _range_end(r1, 1);
        int cnt0 = (e0 - s0) / r0.step + 1;
        int cnt1 = (e1 - s1) / r1.step + 1;
        int k = fixed2 - _lb[2];
        const int _starts[2] = {s0, s1}, _ends[2] = {e0, e1},
                  _steps[2] = {r0.step, r1.step};
        // Contiguous 2-D plane (full row/col ranges) → non-owning 2-D view.
        if (_slice_contiguous(_starts, _ends, _steps, _dims, _lb)) {
            T* base = _is_view() ? _view_ptr : _data.data();
            int start_flat = k * _dims[1] * _dims[0]
                           + (s1 - _lb[1]) * _dims[0]
                           + (s0 - _lb[0]);
            return arr<T, 2>(base + start_flat,
                             std::array<int, 2>{cnt0, cnt1});
        }
        arr<T, 2> result(cnt0, cnt1);
        int out_idx = 0;
        for (int j = s1; j <= e1; j += r1.step) {
            for (int i = s0; i <= e0; i += r0.step) {
                int idx = k * _dims[1] * _dims[0]
                        + (j - _lb[1]) * _dims[0]
                        + (i - _lb[0]);
                if (_is_view()) {
                    result(++out_idx) = _view_ptr[idx];
                } else {
                    result(++out_idx) = _data.data()[idx];
                }
            }
        }
        return result;
    }

    // Fixed first-dimension slice (3-D): arr.slice(1, {1, 3}, {1, 4}) on a
    // 3-D array selects plane i=1 — Fortran ``A(K,:,:)`` lowers to this
    // when the first index is a scalar subscript.  Returns a 2-D array
    // (rank reduction).  A fixed first dim is discontiguous in column-major
    // storage, so the result is always a copy.
    template<int M = N, std::enable_if_t<(M >= 3) && (M <= 3), int> = 0>
    arr<T, 2> slice(int fixed0, range r1, range r2) {
        int s1 = _range_start(r1, 1), e1 = _range_end(r1, 1);
        int s2 = _range_start(r2, 2), e2 = _range_end(r2, 2);
        int cnt1 = (e1 - s1) / r1.step + 1;
        int cnt2 = (e2 - s2) / r2.step + 1;
        int i = fixed0 - _lb[0];
        arr<T, 2> result(cnt1, cnt2);
        int out_idx = 0;
        for (int k = s2; k <= e2; k += r2.step) {
            for (int j = s1; j <= e1; j += r1.step) {
                int idx = i + (j - _lb[1]) * _dims[0]
                        + (k - _lb[2]) * _dims[1] * _dims[0];
                if (_is_view()) {
                    result(++out_idx) = _view_ptr[idx];
                } else {
                    result(++out_idx) = _data.data()[idx];
                }
            }
        }
        return result;
    }

    // Fixed second-dimension slice (3-D): arr.slice({1, 2}, 3, {1, 4}) —
    // Fortran ``A(:,K,:)`` lowers to this when the middle index is a scalar
    // subscript.  Returns a 2-D array (rank reduction); the remaining dims
    // (i contiguous, k stride-d1*d2) are not one contiguous run, so the
    // result is always a copy.
    template<int M = N, std::enable_if_t<(M >= 3) && (M <= 3), int> = 0>
    arr<T, 2> slice(range r0, int fixed1, range r2) {
        int s0 = _range_start(r0, 0), e0 = _range_end(r0, 0);
        int s2 = _range_start(r2, 2), e2 = _range_end(r2, 2);
        int cnt0 = (e0 - s0) / r0.step + 1;
        int cnt2 = (e2 - s2) / r2.step + 1;
        int j = fixed1 - _lb[1];
        arr<T, 2> result(cnt0, cnt2);
        int out_idx = 0;
        for (int k = s2; k <= e2; k += r2.step) {
            for (int i = s0; i <= e0; i += r0.step) {
                int idx = (i - _lb[0]) + j * _dims[0]
                        + (k - _lb[2]) * _dims[1] * _dims[0];
                if (_is_view()) {
                    result(++out_idx) = _view_ptr[idx];
                } else {
                    result(++out_idx) = _data.data()[idx];
                }
            }
        }
        return result;
    }

    // Fixed second- and third-dimension slice (3-D): arr.slice({1, 3}, K, L)
    // on a 3-D array selects the 1-D vector at plane (K, L) — Fortran
    // ``A(:,K,L)`` lowers to this when the last two indices are scalar
    // subscripts (e.g. a Cray-pointee column ``U(1:3) = V(1:3,I,J)``).
    // Returns a 1-D array (rank reduction, mirror of the 2-D
    // ``slice(range, int)`` column path).  The vector is a contiguous run
    // of the column-major backing store, so a stride-1 slice returns a
    // non-owning view; strided slices stay a copy.
    template<int M = N, std::enable_if_t<(M >= 3) && (M <= 3), int> = 0>
    arr<T, 1> slice(range r0, int fixed1, int fixed2) {
        int s0 = _range_start(r0, 0), e0 = _range_end(r0, 0);
        int cnt0 = (e0 - s0) / r0.step + 1;
        int j = fixed1 - _lb[1];
        int k = fixed2 - _lb[2];
        int start_flat = k * _dims[1] * _dims[0]
                       + j * _dims[0]
                       + (s0 - _lb[0]);
        if (r0.step == 1) {
            return _contiguous_slice_view(start_flat, cnt0);
        }
        T* base = _is_view() ? _view_ptr : _data.data();
        arr<T, 1> result(cnt0);
        int out = 0;
        for (int i = s0; i <= e0; i += r0.step)
            result(++out) = base[start_flat + (i - s0)];
        return result;
    }

    arr<T, 1> slice(range r0, range r1, range r2) {
        int s0 = _range_start(r0, 0), e0 = _range_end(r0, 0);
        int s1 = _range_start(r1, 1), e1 = _range_end(r1, 1);
        int s2 = _range_start(r2, 2), e2 = _range_end(r2, 2);
        int cnt0 = (e0 - s0) / r0.step + 1;
        int cnt1 = (e1 - s1) / r1.step + 1;
        int cnt2 = (e2 - s2) / r2.step + 1;
        // Contiguous section → non-owning view (see 2D slice).
        const int _starts[3] = {s0, s1, s2}, _ends[3] = {e0, e1, e2},
                  _steps[3] = {r0.step, r1.step, r2.step};
        if (_slice_contiguous(_starts, _ends, _steps, _dims, _lb)) {
            int start_flat = (s2 - _lb[2]) * _dims[1] * _dims[0]
                           + (s1 - _lb[1]) * _dims[0]
                           + (s0 - _lb[0]);
            return _contiguous_slice_view(start_flat,
                (long long)cnt0 * cnt1 * cnt2);
        }
        arr<T, 1> result(cnt0 * cnt1 * cnt2);
        int out_idx = 0;
        for (int k = s2; k <= e2; k += r2.step) {
            for (int j = s1; j <= e1; j += r1.step) {
                for (int i = s0; i <= e0; i += r0.step) {
                    int idx = (k - _lb[2]) * _dims[1] * _dims[0]
                            + (j - _lb[1]) * _dims[0]
                            + (i - _lb[0]);
                    if (_is_view()) {
                        result(++out_idx) = _view_ptr[idx];
                    } else {
                        result(++out_idx) = _data.data()[idx];
                    }
                }
            }
        }
        return result;
    }

    // 4D slice: arr.slice({1, 3}, {2, 4}, {5, 6}, {7, 8})
    template<int M = N, std::enable_if_t<M >= 4, int> = 0>
    arr<T, 1> slice(range r0, range r1, range r2, range r3) {
        int s0 = _range_start(r0, 0), e0 = _range_end(r0, 0);
        int s1 = _range_start(r1, 1), e1 = _range_end(r1, 1);
        int s2 = _range_start(r2, 2), e2 = _range_end(r2, 2);
        int s3 = _range_start(r3, 3), e3 = _range_end(r3, 3);
        int cnt0 = (e0 - s0) / r0.step + 1;
        int cnt1 = (e1 - s1) / r1.step + 1;
        int cnt2 = (e2 - s2) / r2.step + 1;
        int cnt3 = (e3 - s3) / r3.step + 1;
        // Contiguous section → non-owning view (see 2D slice).
        const int _starts[4] = {s0, s1, s2, s3}, _ends[4] = {e0, e1, e2, e3},
                  _steps[4] = {r0.step, r1.step, r2.step, r3.step};
        if (_slice_contiguous(_starts, _ends, _steps, _dims, _lb)) {
            int start_flat = (s3 - _lb[3]) * _dims[2] * _dims[1] * _dims[0]
                           + (s2 - _lb[2]) * _dims[1] * _dims[0]
                           + (s1 - _lb[1]) * _dims[0]
                           + (s0 - _lb[0]);
            return _contiguous_slice_view(start_flat,
                (long long)cnt0 * cnt1 * cnt2 * cnt3);
        }
        arr<T, 1> result(cnt0 * cnt1 * cnt2 * cnt3);
        int out_idx = 0;
        for (int l = s3; l <= e3; l += r3.step) {
            for (int k = s2; k <= e2; k += r2.step) {
                for (int j = s1; j <= e1; j += r1.step) {
                    for (int i = s0; i <= e0; i += r0.step) {
                        int idx = (l - _lb[3]) * _dims[2] * _dims[1] * _dims[0]
                                + (k - _lb[2]) * _dims[1] * _dims[0]
                                + (j - _lb[1]) * _dims[0]
                                + (i - _lb[0]);
                        if (_is_view()) {
                            result(++out_idx) = _view_ptr[idx];
                        } else {
                            result(++out_idx) = _data.data()[idx];
                        }
                    }
                }
            }
        }
        return result;
    }

    // ── Variadic slice: one template for every remaining combination ──
    // Each argument is a `range` (lowered as ``range{lo, hi[, step]}``) or
    // a scalar ``int`` (fixed subscript, folded into the flat offset).
    // Output rank = number of range arguments.  The per-dimension overload
    // family above would need 2^N members (3-D: 5 of 8 today, 4-D: only the
    // all-range case) — a single template covers 4-D/5-D/... sections with
    // scalar subscripts, e.g. A(:,K,L,M) → slice(range{1,3}, K, L, M) and
    // A(K,L,M,:) → slice(K, L, M, range{1,7}), with no further overloads.
    // Overload resolution keeps the exact-signature members above preferred
    // (gap_slice_variadic pins the combinations this template serves), so
    // their semantics — including the flat arr<T,1> result of the all-range
    // forms — are unchanged.
    template<typename... Args>
    static constexpr int _slice_range_count =
        (0 + ... + (std::is_same_v<std::decay_t<Args>, range> ? 1 : 0));

    template<typename... Args,
             std::enable_if_t<(sizeof...(Args) >= 1) && (sizeof...(Args) <= N)
                 && ((std::is_same_v<std::decay_t<Args>, range>
                      || std::is_same_v<std::decay_t<Args>, int>) && ...)
                 && (std::is_same_v<std::decay_t<Args>, range> || ...), int> = 0>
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
                      && _slice_contiguous(starts, ends, steps, _dims, _lb);
        return _slice_finish<R>(start_flat, cnts, range_stride, contig,
                                std::make_index_sequence<R>{});
    }

    template<int R, size_t... Rs>
    arr<T, R> _slice_finish(int start_flat, const int* cnts,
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
                src += c * range_stride[r];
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
    r._dims = a.dims(); r._lb.fill(1); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<T,N> operator-(const arr<T,N>& a, const arr<T,N>& b) {
    arr<T,N> r; r._data = Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity())
                          - Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity());
    r._dims = a.dims(); r._lb.fill(1); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<T,N> operator*(const arr<T,N>& a, const arr<T,N>& b) {
    arr<T,N> r; r._data = Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity())
                          .cwiseProduct(Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()));
    r._dims = a.dims(); r._lb.fill(1); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<T,N> operator/(const arr<T,N>& a, const arr<T,N>& b) {
    arr<T,N> r; r._data = Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity())
                          .cwiseQuotient(Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()));
    r._dims = a.dims(); r._lb.fill(1); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<T,N> operator-(const arr<T,N>& a) {
    arr<T,N> r; r._data = -Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity());
    r._dims = a.dims(); r._lb.fill(1); return r;
}

// Scalar-array operators (arithmetic element types only)
template<typename T, int N, typename S,
         std::enable_if_t<_is_eigen_type_v<T> && std::is_arithmetic_v<S>, int> = 0>
inline arr<T,N> operator+(const arr<T,N>& a, S s) {
    arr<T,N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() + static_cast<T>(s)).matrix();
    r._dims = a.dims(); r._lb.fill(1); return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<T,N> operator-(const arr<T,N>& a, S s) {
    arr<T,N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() - static_cast<T>(s)).matrix();
    r._dims = a.dims(); r._lb.fill(1); return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<T,N> operator*(const arr<T,N>& a, S s) {
    arr<T,N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() * static_cast<T>(s)).matrix();
    r._dims = a.dims(); r._lb.fill(1); return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<T,N> operator/(const arr<T,N>& a, S s) {
    arr<T,N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() / static_cast<T>(s)).matrix();
    r._dims = a.dims(); r._lb.fill(1); return r;
}

template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<T,N> operator+(S s, const arr<T,N>& a) { return a + static_cast<T>(s); }
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<T,N> operator*(S s, const arr<T,N>& a) { return a * static_cast<T>(s); }

// Comparison operators return arr<f2c_logical, N> (arithmetic element types only)
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<f2c_logical, N> operator>(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_logical, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array()
              > Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()).array())
              .template cast<f2c_logical>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<f2c_logical, N> operator<(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_logical, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array()
              < Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()).array())
              .template cast<f2c_logical>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<f2c_logical, N> operator>=(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_logical, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array()
              >= Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()).array())
              .template cast<f2c_logical>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<f2c_logical, N> operator<=(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_logical, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array()
              <= Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()).array())
              .template cast<f2c_logical>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<f2c_logical, N> operator==(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_logical, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array()
              == Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()).array())
              .template cast<f2c_logical>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); return r;
}
template<typename T, int N, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<f2c_logical, N> operator!=(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_logical, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array()
              != Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(b.data(), b.capacity()).array())
              .template cast<f2c_logical>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); return r;
}

// Scalar comparison (arithmetic element types only)
template<typename T, int N, typename S,
         std::enable_if_t<_is_eigen_type_v<T> && std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_logical, N> operator>(const arr<T,N>& a, S s) {
    arr<f2c_logical, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() > static_cast<T>(s))
              .template cast<f2c_logical>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_logical, N> operator<(const arr<T,N>& a, S s) {
    arr<f2c_logical, N> r;
    r._data = (Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(a.data(), a.capacity()).array() < static_cast<T>(s))
              .template cast<f2c_logical>() * (-1);
    r._dims = a.dims(); r._lb.fill(1); return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_logical, N> operator>(S s, const arr<T,N>& a) { return a < static_cast<T>(s); }
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_logical, N> operator<(S s, const arr<T,N>& a) { return a > static_cast<T>(s); }

// ── Vector subscript: gather elements at positions from idx array ──
// Fortran: a(idx) where idx = [2, 5, 8] → returns elements at 2, 5, 8
template<typename T, int N>
inline arr<T, 1> vector_subscript(const arr<T, N>& a, const arr<f2c_integer, 1>& idx) {
    arr<T, 1> result(static_cast<int>(idx.size()));
    for (int i = 1; i <= (int)idx.size(); ++i) {
        result(i) = a(idx(i));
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
inline f2c_logical associated(const arr<T, N>& a) {
    return f2c_logical(a.capacity() > 0 ? -1 : 0);
}

// ── ALLOCATED intrinsic for f2c::arr ──
// Same storage test as ASSOCIATED: an owning arr is allocated exactly when it
// holds elements (capacity > 0).  Mirrors Fortran ALLOCATED on an ALLOCATABLE
// array: false right after declaration, true after ALLOCATE (.resize).
template<typename T, int N>
inline f2c_logical allocated(const arr<T, N>& a) {
    return f2c_logical(a.capacity() > 0 ? -1 : 0);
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
    if (lo > hi) {
        return arr<T, 1>(0);   // empty section a(1:0) — legal Fortran
    }
    if (step == 1) {
        return arr<T, 1>(base + (lo - lb), std::array<int, 1>{hi - lo + 1});
    }
    arr<T, 1> result((hi - lo) / step + 1);
    int out = 0;
    for (int i = lo; i <= hi; i += step) {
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
// section-assignment semantics).  An empty section (``lo > hi``, legal
// Fortran) visits nothing.  ``step`` (per-dimension, default 1) selects
// strided sections ``a(1:5:2)``; strided writes are NOT supported (a
// strided section is a value, not a writable view — the write paths only
// ever pass step=1).
template<typename T, typename Fn>
inline void _raw_section_walk(T* base, std::initializer_list<int> extents,
                              std::initializer_list<int> lb,
                              std::initializer_list<int> lo,
                              std::initializer_list<int> hi,
                              std::initializer_list<int> step, Fn&& fn) {
    int n = static_cast<int>(extents.size());
    int e[8] = {1}, b[8] = {1}, l[8] = {1}, h[8] = {1};
    int s[8];
    for (int i = 0; i < 8; ++i) s[i] = 1;
    int k = 0; for (int v : extents) { if (k < 8) e[k] = v; ++k; }
    k = 0; for (int v : lb) { if (k < 8) b[k] = v; ++k; }
    k = 0; for (int v : lo) { if (k < 8) l[k] = v; ++k; }
    k = 0; for (int v : hi) { if (k < 8) h[k] = v; ++k; }
    k = 0; for (int v : step) { if (k < 8) s[k] = v; ++k; }
    int idx[8] = {0};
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

template<typename T>
inline arr<T, 1> raw_array_slice(T* base, std::initializer_list<int> extents,
                                 std::initializer_list<int> lb,
                                 std::initializer_list<int> lo,
                                 std::initializer_list<int> hi,
                                 std::initializer_list<int> step = {1}) {
    int cnt = 1;
    int n = static_cast<int>(extents.size());
    const int* h = hi.begin();
    const int* l = lo.begin();
    const int* s = step.begin();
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

} // namespace f2c
