// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — Unified Fortran Array Types (Eigen-based)
//
// Replaces: arr1d, arr2d, arr3d, common_arr[123]d, col_arr[23]d
// with two types:
//   f2c::arr<T, N>       — owning array  (Eigen::Matrix backend)
//   f2c::arr_view<T, N>  — non-owning view (Eigen::Map backend)
//
// Both provide 1-based Fortran-style () indexing, column-major
// storage, and .data() / .capacity() for write.h compatibility.
//
// Eigen handles element-wise arithmetic via expression templates,
// eliminating the hand-written for-loop operator overloads.
// ═══════════════════════════════════════════════════════════════
#pragma once

#include "runtime/eigen3/Eigen/Dense"
#include <array>
#include <cstring>
#include <type_traits>
#include <cassert>

namespace f2c {

// ── Forward declaration ───────────────────────────────────────
template<typename T, int N> struct arr;
template<typename T, int N> struct arr_view;

// ── Helper: compute column-major flat index ───────────────────
// Fortran: a(i,j) = data[(j-1)*dim1 + (i-1)]
// For N-D:  data[(i_N-1)*prod(d1..d{N-1}) + ... + (i_1-1)]
namespace detail {
    template<typename Index>
    inline Index flat_index(Index i1, Index d1) {
        return i1;
    }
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
//  arr<T, N> — owning column-major array
//  Backed by Eigen::Matrix<T, Dynamic, 1> (column vector) for
//  aligned allocation, move semantics, and arithmetic support.
// ═══════════════════════════════════════════════════════════════
template<typename T, int N>
struct arr {
    using Storage = Eigen::Matrix<T, Eigen::Dynamic, 1>;
    Storage _data;
    std::array<int, N> _dims = {};

    arr() = default;
    arr(const arr&) = default;
    arr(arr&&) = default;
    arr& operator=(const arr&) = default;
    arr& operator=(arr&&) = default;

    // Construct with dimensions, zero-initialized
    explicit arr(std::array<int, N> dims)
        : _dims(dims) {
        int s = 1; for (auto d : dims) s *= d;
        _data.resize(s);
        if constexpr (std::is_arithmetic_v<T>) _data.setZero();
    }

    // Direct dimension constructors (supports gm2def{40} / gm2def(40))
    template<int M = N, std::enable_if_t<M == 1, int> = 0>
    explicit arr(int d1) : arr(std::array<int, 1>{d1}) {}
    template<int M = N, std::enable_if_t<M == 2, int> = 0>
    explicit arr(int d1, int d2) : arr(std::array<int, 2>{d1, d2}) {}
    template<int M = N, std::enable_if_t<M == 3, int> = 0>
    explicit arr(int d1, int d2, int d3) : arr(std::array<int, 3>{d1, d2, d3}) {}

    // Construct from pointer + dims (copy data, own storage)
    arr(const T* src, std::array<int, N> dims)
        : _data([&]() {
            int s = 1; for (auto d : dims) s *= d;
            return Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(src, s);
          }()), _dims(dims) {}

    // Move from Eigen vector
    arr(Storage&& data, std::array<int, N> dims)
        : _data(std::move(data)), _dims(dims) {}

    // 1-based Fortran indexing (flat, works for all dimensions)
    T& operator()(int i) {
        return _data(i - 1);
    }
    const T& operator()(int i) const {
        return _data(i - 1);
    }

    T& operator()(int i, int j) {
        static_assert(N == 2, "2-arg call requires 2D array");
        return _data((j - 1) * _dims[0] + (i - 1));
    }
    const T& operator()(int i, int j) const {
        static_assert(N == 2, "2-arg call requires 2D array");
        return _data((j - 1) * _dims[0] + (i - 1));
    }

    T& operator()(int i, int j, int k) {
        static_assert(N == 3, "3-arg call requires 3D array");
        return _data(((k - 1) * _dims[1] + (j - 1)) * _dims[0] + (i - 1));
    }
    const T& operator()(int i, int j, int k) const {
        static_assert(N == 3, "3-arg call requires 3D array");
        return _data(((k - 1) * _dims[1] + (j - 1)) * _dims[0] + (i - 1));
    }

    // 0-based flat access
    T& operator[](int i) { return _data[i]; }
    const T& operator[](int i) const { return _data[i]; }

    // Scalar broadcast
    void operator=(T val) { _data.setConstant(val); }

    // Initializer list
    void operator=(std::initializer_list<T> il) {
        int n = static_cast<int>(il.size()) < _data.size()
                ? static_cast<int>(il.size()) : _data.size();
        std::copy(il.begin(), il.begin() + n, _data.data());
    }

    // ── Segmented access via proxy (supports segment(1,n) = {...}) ──
    struct segment_proxy {
        T* _ptr;
        int _count;
        void operator=(std::initializer_list<T> il) {
            int n = static_cast<int>(il.size()) < _count ? static_cast<int>(il.size()) : _count;
            std::copy(il.begin(), il.begin() + n, _ptr);
        }
    };
    // 1D segment: a.segment(1, 5) returns proxy, a.segment(1, 5) = {1,2,3,4,5};
    segment_proxy segment(int start_1based, int count) {
        return {&_data[start_1based - 1], count};
    }

    // Fill 2D column: a.set_col(j, {vals...})
    void set_col(int j_1based, std::initializer_list<T> il) {
        int nr = _dims[0];
        int n = static_cast<int>(il.size()) < nr ? static_cast<int>(il.size()) : nr;
        T* col_ptr = &_data[(j_1based - 1) * nr];
        std::copy(il.begin(), il.begin() + n, col_ptr);
    }

    // Fill 2D row: a.set_row(i, {vals...})
    void set_row(int i_1based, std::initializer_list<T> il) {
        int nc = _dims[1];
        int n = static_cast<int>(il.size()) < nc ? static_cast<int>(il.size()) : nc;
        for (int j = 0; j < n; j++)
            _data[j * _dims[0] + (i_1based - 1)] = il.begin()[j];
    }

    // write.h compatibility
    int capacity() const { return static_cast<int>(_data.size()); }
    int size() const { return capacity(); }
    const T* data() const { return _data.data(); }
    T* data() { return _data.data(); }

    // Resize storage (for ALLOCATE compat)
    void resize(int n) { _data.resize(n); _dims[0] = n; }
    // DEALLOCATE compat
    void clear() { _data.resize(0); _dims[0] = 0; }
    void shrink_to_fit() {}

    // Dimension queries
    int extent(int dim) const { return _dims[dim]; }
    const std::array<int, N>& dims() const { return _dims; }

    // Compound assignment via Eigen
    arr& operator+=(const arr& o) { _data += o._data; return *this; }
    arr& operator-=(const arr& o) { _data -= o._data; return *this; }
    arr& operator*=(const arr& o) { _data = _data.cwiseProduct(o._data); return *this; }
    arr& operator/=(const arr& o) { _data = _data.cwiseQuotient(o._data); return *this; }
    arr& operator+=(T s) { _data.array() += s; return *this; }
    arr& operator-=(T s) { _data.array() -= s; return *this; }
    arr& operator*=(T s) { _data.array() *= s; return *this; }
    arr& operator/=(T s) { _data.array() /= s; return *this; }
};

// ── Binary operators for arr<T,N> (return new arr) ────────────
template<typename T, int N>
inline arr<T,N> operator+(const arr<T,N>& a, const arr<T,N>& b) {
    arr<T,N> r; r._data = a._data + b._data; r._dims = a._dims; return r;
}
template<typename T, int N>
inline arr<T,N> operator-(const arr<T,N>& a, const arr<T,N>& b) {
    arr<T,N> r; r._data = a._data - b._data; r._dims = a._dims; return r;
}
template<typename T, int N>
inline arr<T,N> operator*(const arr<T,N>& a, const arr<T,N>& b) {
    arr<T,N> r; r._data = a._data.cwiseProduct(b._data); r._dims = a._dims; return r;
}
template<typename T, int N>
inline arr<T,N> operator/(const arr<T,N>& a, const arr<T,N>& b) {
    arr<T,N> r; r._data = a._data.cwiseQuotient(b._data); r._dims = a._dims; return r;
}
template<typename T, int N>
inline arr<T,N> operator-(const arr<T,N>& a) {
    arr<T,N> r; r._data = -a._data; r._dims = a._dims; return r;
}

// Scalar-array operators
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<T,N> operator+(const arr<T,N>& a, S s) {
    arr<T,N> r; r._data = (a._data.array() + static_cast<T>(s)).matrix(); r._dims = a._dims; return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<T,N> operator-(const arr<T,N>& a, S s) {
    arr<T,N> r; r._data = (a._data.array() - static_cast<T>(s)).matrix(); r._dims = a._dims; return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<T,N> operator*(const arr<T,N>& a, S s) {
    arr<T,N> r; r._data = (a._data.array() * static_cast<T>(s)).matrix(); r._dims = a._dims; return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<T,N> operator/(const arr<T,N>& a, S s) {
    arr<T,N> r; r._data = (a._data.array() / static_cast<T>(s)).matrix(); r._dims = a._dims; return r;
}

// Commuted scalar ops
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<T,N> operator+(S s, const arr<T,N>& a) { return a + static_cast<T>(s); }
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<T,N> operator*(S s, const arr<T,N>& a) { return a * static_cast<T>(s); }

// Comparison operators return arr<f2c_logical, N>
template<typename T, int N>
inline arr<f2c_logical, N> operator>(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_logical, N> r; r._data = (a._data.array() > b._data.array())
        .template cast<f2c_logical>() * (-1); r._dims = a._dims; return r;
}
template<typename T, int N>
inline arr<f2c_logical, N> operator<(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_logical, N> r; r._data = (a._data.array() < b._data.array())
        .template cast<f2c_logical>() * (-1); r._dims = a._dims; return r;
}
template<typename T, int N>
inline arr<f2c_logical, N> operator>=(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_logical, N> r; r._data = (a._data.array() >= b._data.array())
        .template cast<f2c_logical>() * (-1); r._dims = a._dims; return r;
}
template<typename T, int N>
inline arr<f2c_logical, N> operator<=(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_logical, N> r; r._data = (a._data.array() <= b._data.array())
        .template cast<f2c_logical>() * (-1); r._dims = a._dims; return r;
}
template<typename T, int N>
inline arr<f2c_logical, N> operator==(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_logical, N> r; r._data = (a._data.array() == b._data.array())
        .template cast<f2c_logical>() * (-1); r._dims = a._dims; return r;
}
template<typename T, int N>
inline arr<f2c_logical, N> operator!=(const arr<T,N>& a, const arr<T,N>& b) {
    arr<f2c_logical, N> r; r._data = (a._data.array() != b._data.array())
        .template cast<f2c_logical>() * (-1); r._dims = a._dims; return r;
}

// Comparison with scalar
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_logical, N> operator>(const arr<T,N>& a, S s) {
    arr<f2c_logical, N> r; r._data = (a._data.array() > static_cast<T>(s))
        .template cast<f2c_logical>() * (-1); r._dims = a._dims; return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_logical, N> operator<(const arr<T,N>& a, S s) {
    arr<f2c_logical, N> r; r._data = (a._data.array() < static_cast<T>(s))
        .template cast<f2c_logical>() * (-1); r._dims = a._dims; return r;
}
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_logical, N> operator>(S s, const arr<T,N>& a) { return a < static_cast<T>(s); }
template<typename T, int N, typename S,
         std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<f2c_logical, N> operator<(S s, const arr<T,N>& a) { return a > static_cast<T>(s); }


// ═══════════════════════════════════════════════════════════════
//  arr_view<T, N> — non-owning column-major array view
//  Backed by Eigen::Map, used for COMMON block arrays,
//  EQUIVALENCE aliases, and array slices.
// ═══════════════════════════════════════════════════════════════
template<typename T, int N>
struct arr_view {
    T* _ptr = nullptr;
    int _total = 0;
    std::array<int, N> _dims = {};
    std::array<int, N> _lb = {};

    arr_view() = default;

    arr_view(T* ptr, std::array<int, N> dims, std::array<int, N> lb = {})
        : _ptr(ptr), _dims(dims) {
        _lb.fill(1);
        for (int i = 0; i < N; i++) _lb[i] = lb[i];
        _total = 1;
        for (auto d : dims) _total *= d;
    }

    // 1-based Fortran indexing
    T& operator()(int i) {
        static_assert(N == 1, "1-arg call requires 1D view");
        return _ptr[i - _lb[0]];
    }
    const T& operator()(int i) const {
        static_assert(N == 1, "1-arg call requires 1D view");
        return _ptr[i - _lb[0]];
    }

    T& operator()(int i, int j) {
        static_assert(N == 2, "2-arg call requires 2D view");
        return _ptr[(j - _lb[1]) * _dims[0] + (i - _lb[0])];
    }
    const T& operator()(int i, int j) const {
        static_assert(N == 2, "2-arg call requires 2D view");
        return _ptr[(j - _lb[1]) * _dims[0] + (i - _lb[0])];
    }

    T& operator()(int i, int j, int k) {
        static_assert(N == 3, "3-arg call requires 3D view");
        return _ptr[((k - _lb[2]) * _dims[1] + (j - _lb[1])) * _dims[0] + (i - _lb[0])];
    }
    const T& operator()(int i, int j, int k) const {
        static_assert(N == 3, "3-arg call requires 3D view");
        return _ptr[((k - _lb[2]) * _dims[1] + (j - _lb[1])) * _dims[0] + (i - _lb[0])];
    }

    // 0-based flat access
    T& operator[](int i) { return _ptr[i]; }
    const T& operator[](int i) const { return _ptr[i]; }

    // Scalar broadcast
    void operator=(T val) { for (int i = 0; i < _total; i++) _ptr[i] = val; }

    // Initializer list
    void operator=(std::initializer_list<T> il) {
        int n = static_cast<int>(il.size()) < _total ? static_cast<int>(il.size()) : _total;
        std::copy(il.begin(), il.begin() + n, _ptr);
    }

    // write.h compatibility
    int capacity() const { return _total; }
    int size() const { return _total; }
    const T* data() const { return _ptr; }
    T* data() { return _ptr; }

    int extent(int dim) const { return _dims[dim]; }
    int lbound(int dim) const { return _lb[dim]; }

    // Address-of: returns pointer to data (ABI compat for &arr)
    T* operator&() { return _ptr; }
    const T* operator&() const { return _ptr; }

    // ── COMMON block binding (compatible with old common_arr interface) ──
    void _bind(char* base, int& offset) {
        int total = 1;
        for (auto d : _dims) total *= d;
        _ptr = reinterpret_cast<T*>(base + offset);
        _total = total;
        offset += static_cast<int>(sizeof(T) * total);
    }

    // Create a view from raw pointer (dims must already be set)
    void _bind(T* ptr) {
        _ptr = ptr;
        _total = 1;
        for (auto d : _dims) _total *= d;
    }

    // Compound assignment (via Map, writes back to original memory)
    // Compound assignment (via raw pointer loop)
    arr_view& operator+=(const arr_view& o) { for (int i = 0; i < _total; i++) _ptr[i] += o._ptr[i]; return *this; }
    arr_view& operator-=(const arr_view& o) { for (int i = 0; i < _total; i++) _ptr[i] -= o._ptr[i]; return *this; }
    arr_view& operator+=(T s) { for (int i = 0; i < _total; i++) _ptr[i] += s; return *this; }
    arr_view& operator-=(T s) { for (int i = 0; i < _total; i++) _ptr[i] -= s; return *this; }
    arr_view& operator*=(T s) { for (int i = 0; i < _total; i++) _ptr[i] *= s; return *this; }
    arr_view& operator/=(T s) { for (int i = 0; i < _total; i++) _ptr[i] /= s; return *this; }
};

// ── Convenience aliases (prefixed with v2 to avoid collision with old arr1d/2d/3d) ──
template<typename T> using arr1d_v2 = arr<T, 1>;
template<typename T> using arr2d_v2 = arr<T, 2>;
template<typename T> using arr3d_v2 = arr<T, 3>;
template<typename T> using arr_view1d = arr_view<T, 1>;
template<typename T> using arr_view2d = arr_view<T, 2>;
template<typename T> using arr_view3d = arr_view<T, 3>;

} // namespace f2c
