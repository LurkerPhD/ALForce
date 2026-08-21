// deepf2c runtime — Array Intrinsic Functions (v2)
#pragma once
#include "array_v2.h"
#include <cmath>
#include <algorithm>
#include <cstring>

namespace f2c {

// ── ABS ─────────────────────────────────────────────────────────
template<typename T, int N>
inline arr<T, N> abs(const arr<T, N>& a) {
    arr<T, N> r; int n = a.capacity();
    r._data.resize(n); r._dims = a.dims(); r._lb.fill(1);
    for (int i = 0; i < n; i++) r._data[i] = std::abs(a.data()[i]);
    return r;
}

// ── SUM ─────────────────────────────────────────────────────────
template<typename T, int N> inline T sum(const arr<T, N>& a) {
    T s = T(0); auto* d = a.data(); for (int i = 0; i < a.capacity(); i++) s += d[i]; return s;
}

// ── SHAPE(a) — shape of an array (Fortran inquiry function) ──
// Fortran standard: SHAPE returns a rank-1 integer array whose elements
// are the extents of each dimension of a (length == RANK(a)), e.g.
// SHAPE(ROWS(3,3)) == [3, 3].
template<typename T, int N>
inline arr<int, 1> shape(const arr<T, N>& a) {
    arr<int, 1> r(std::array<int, 1>{N});
    const auto& dims = a.shape();
    for (int i = 0; i < N; i++) r.data()[i] = dims[i];
    return r;
}

// ── PRODUCT ─────────────────────────────────────────────────────
template<typename T, int N> inline T product(const arr<T, N>& a) {
    T p = T(1); auto* d = a.data(); for (int i = 0; i < a.capacity(); i++) p *= d[i]; return p;
}

// ── MAXVAL / MINVAL ─────────────────────────────────────────────
template<typename T, int N> inline T maxval(const arr<T, N>& a) {
    T m = a.data()[0]; for (int i = 1; i < a.capacity(); i++) if (a.data()[i] > m) m = a.data()[i]; return m;
}
template<typename T, int N> inline T minval(const arr<T, N>& a) {
    T m = a.data()[0]; for (int i = 1; i < a.capacity(); i++) if (a.data()[i] < m) m = a.data()[i]; return m;
}

// ── MAXLOC / MINLOC (Fortran: 1-based) ──────────────────────────
template<typename T, int N> inline f2c_integer maxloc(const arr<T, N>& a) {
    int idx = 0; for (int i = 1; i < a.capacity(); i++) if (a.data()[i] > a.data()[idx]) idx = i;
    return static_cast<f2c_integer>(idx + 1);
}
template<typename T, int N> inline f2c_integer minloc(const arr<T, N>& a) {
    int idx = 0; for (int i = 1; i < a.capacity(); i++) if (a.data()[i] < a.data()[idx]) idx = i;
    return static_cast<f2c_integer>(idx + 1);
}

// ── SIZE ────────────────────────────────────────────────────────
template<typename T, int N> inline f2c_integer size(const arr<T, N>& a, int dim = 0) {
    return dim > 0 ? a.extent(dim - 1) : a.capacity();
}

// ── DOT_PRODUCT ─────────────────────────────────────────────────
template<typename T, int N>
inline T dot_product(const arr<T, N>& a, const arr<T, N>& b) {
    T s = T(0); for (int i = 0; i < a.capacity(); i++) s += a.data()[i] * b.data()[i]; return s;
}

// ── MATMUL ──────────────────────────────────────────────────────
template<typename T>
inline arr<T, 2> matmul(const arr<T, 2>& a, const arr<T, 2>& b) {
    using Mat = Eigen::Matrix<T, Eigen::Dynamic, Eigen::Dynamic, Eigen::ColMajor>;
    Eigen::Map<const Mat> am(a.data(), a.extent(0), a.extent(1));
    Eigen::Map<const Mat> bm(b.data(), b.extent(0), b.extent(1));
    Mat cm = am * bm;
    arr<T, 2> r; r._data = Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(cm.data(), cm.size());
    r._dims = {static_cast<int>(cm.rows()), static_cast<int>(cm.cols())}; r._lb.fill(1); return r;
}

// Fortran MATMUL(matrix, vector) → vector: A(m,n) * x(n) = y(m).
template<typename T>
inline arr<T, 1> matmul(const arr<T, 2>& a, const arr<T, 1>& b) {
    using Mat = Eigen::Matrix<T, Eigen::Dynamic, Eigen::Dynamic, Eigen::ColMajor>;
    using Vec = Eigen::Matrix<T, Eigen::Dynamic, 1>;
    Eigen::Map<const Mat> am(a.data(), a.extent(0), a.extent(1));
    Eigen::Map<const Vec> bv(b.data(), b.extent(0));
    Vec rv = am * bv;
    arr<T, 1> r; r._data = Eigen::Map<const Vec>(rv.data(), rv.size());
    r._dims = {static_cast<int>(rv.size())}; r._lb.fill(1); return r;
}

// Fortran MATMUL(vector, matrix) → vector: x(1,n) * A(n,m) = y(1,m).
template<typename T>
inline arr<T, 1> matmul(const arr<T, 1>& a, const arr<T, 2>& b) {
    using Mat = Eigen::Matrix<T, Eigen::Dynamic, Eigen::Dynamic, Eigen::ColMajor>;
    using Vec = Eigen::Matrix<T, Eigen::Dynamic, 1>;
    Eigen::Map<const Vec> av(a.data(), a.extent(0));
    Eigen::Map<const Mat> bm(b.data(), b.extent(0), b.extent(1));
    // Row-vector × matrix: a^T is (n,1); (a^T * B)^T = B^T * a.
    Eigen::Map<const Mat> bmt(b.data(), b.extent(1), b.extent(0));
    Vec rv = bmt * av;
    arr<T, 1> r; r._data = Eigen::Map<const Vec>(rv.data(), rv.size());
    r._dims = {static_cast<int>(rv.size())}; r._lb.fill(1); return r;
}

// ── TRANSPOSE ───────────────────────────────────────────────────
template<typename T>
inline arr<T, 2> transpose(const arr<T, 2>& a) {
    using Mat = Eigen::Matrix<T, Eigen::Dynamic, Eigen::Dynamic, Eigen::ColMajor>;
    Eigen::Map<const Mat> am(a.data(), a.extent(0), a.extent(1));
    Mat tm = am.transpose();
    arr<T, 2> r; r._data = Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(tm.data(), tm.size());
    r._dims = {static_cast<int>(tm.rows()), static_cast<int>(tm.cols())}; r._lb.fill(1); return r;
}

// ── ANY / ALL / COUNT ───────────────────────────────────────────
template<int N> inline bool any(const arr<f2c_logical, N>& a) {
    for (int i = 0; i < a.capacity(); i++) if (a.data()[i]) return true; return false;
}
template<int N> inline bool all(const arr<f2c_logical, N>& a) {
    for (int i = 0; i < a.capacity(); i++) if (!a.data()[i]) return false; return true;
}
template<int N> inline f2c_integer count(const arr<f2c_logical, N>& a) {
    f2c_integer c = 0; for (int i = 0; i < a.capacity(); i++) if (a.data()[i]) c++; return c;
}

// ── CSHIFT (circular shift) ─────────────────────────────────────
template<typename T>
inline arr<T, 1> cshift(const arr<T, 1>& a, f2c_integer shift) {
    int n = a.capacity(); auto* d = a.data();
    arr<T, 1> r; r._dims = a.dims(); r._data.resize(n);
    shift = ((shift % n) + n) % n;
    for (int i = 0; i < n; i++) r._data[i] = d[(i + static_cast<int>(shift)) % n];
    return r;
}

// ── EOSHIFT (end-off shift) ─────────────────────────────────────
template<typename T>
inline arr<T, 1> eoshift(const arr<T, 1>& a, f2c_integer shift) {
    int n = a.capacity(); auto* d = a.data();
    arr<T, 1> r; r._dims = a.dims(); r._data.resize(n); r._data.setZero();
    if (shift > 0 && shift < n)
        for (int i = 0; i < n - shift; i++) r._data[i] = d[i + static_cast<int>(shift)];
    else if (shift < 0 && -shift < n)
        for (int i = static_cast<int>(-shift); i < n; i++) r._data[i] = d[i - static_cast<int>(-shift)];
    else if (shift == 0) std::copy(d, d + n, r._data.data());
    return r;
}

// ── PACK (masked selection) ─────────────────────────────────────
template<typename T>
inline arr<T, 1> pack(const arr<T, 1>& a, const arr<f2c_logical, 1>& mask) {
    int na = a.capacity();
    f2c_integer cnt = 0;
    for (int i = 0; i < na; i++) if (mask.data()[i]) cnt++;
    arr<T, 1> r; r._dims = {static_cast<int>(cnt)}; r._data.resize(static_cast<int>(cnt));
    f2c_integer j = 0;
    for (int i = 0; i < na; i++) if (mask.data()[i]) r._data[j++] = a.data()[i];
    return r;
}

// ── UNPACK (scatter with fill) ─────────────────────────────────
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<T, 1> unpack(const arr<T, 1>& vec, const arr<f2c_logical, 1>& mask, S fill_val) {
    T fill = static_cast<T>(fill_val);
    int nm = mask.capacity();
    arr<T, 1> r; r._dims = mask.dims(); r._data.resize(nm); r._data.setConstant(fill);
    f2c_integer j = 0;
    for (int i = 0; i < nm; i++) if (mask.data()[i]) r._data[i] = vec.data()[j++];
    return r;
}

// ── POW (element-wise power for arrays) ──────────────────────
template<typename T, int N, typename I,
         std::enable_if_t<std::is_integral_v<I>, int> = 0>
inline arr<T, N> pow(const arr<T, N>& a, I m) {
    return pow_int(a, static_cast<f2c_integer>(m));
}

template<typename T, int N>
inline arr<T, N> pow(const arr<T, N>& a, f2c_double y) {
    int n = a.capacity(); auto* d = a.data();
    arr<T, N> r; r._dims = a.dims(); r._data.resize(n);
    for (int i = 0; i < n; i++) r._data[i] = static_cast<T>(std::pow(static_cast<f2c_double>(d[i]), y));
    return r;
}

// ── POW_INT (element-wise integer power for arrays) ───────────
template<typename T, int N>
inline arr<T, N> pow_int(const arr<T, N>& a, f2c_integer m) {
    int n = a.capacity(); auto* d = a.data();
    arr<T, N> r; r._dims = a.dims(); r._data.resize(n);
    for (int i = 0; i < n; i++) r._data[i] = f2c::pow_int(d[i], m);
    return r;
}

// ── RESHAPE ────────────────────────────────────────────────────
// Runtime shape vector overload (rank-1 integer array, e.g. the result
// of a SHAPE() inquiry call): RESHAPE(SOURCE, SHAPE) with a computed shape.
template<typename T>
inline arr<T, 2> reshape(const arr<T, 1>& source, const arr<int, 1>& shape) {
    if (shape.capacity() < 2) return arr<T, 2>(source.data(), {1, 1});
    int nr = shape.data()[0], nc = shape.data()[1];
    arr<T, 2> r; r._dims = {nr, nc}; r._data.resize(nr * nc);
    int m = source.capacity();
    for (int i = 0; i < nr * nc; i++) r._data[i] = (i < m) ? source.data()[i] : T(0);
    return r;
}
template<typename T>
inline arr<T, 2> reshape(const arr<T, 1>& source, std::initializer_list<int> shape) {
    return reshape(source, arr<int, 1>{shape});
}
// 3-arg overload: dispatches on arg3.size() to distinguish PAD (1 elem) vs ORDER (2 elem).
// This avoids C++ overload ambiguity when source element type is int (f2c_integer),
// where both PAD (init_list<T>) and ORDER (init_list<int>) have the same type.
template<typename T>
inline arr<T, 2> reshape(const arr<T, 1>& source, std::initializer_list<int> shape,
                          std::initializer_list<int> arg3) {
    if (arg3.size() <= 1) {
        T pad_val = arg3.size() > 0 ? static_cast<T>(*arg3.begin()) : T(0);
        if (shape.size() < 2) return arr<T, 2>(source.data(), {1, 1});
        auto it = shape.begin();
        int nr = *it++, nc = *it++;
        arr<T, 2> r; r._dims = {nr, nc}; r._data.resize(nr * nc); r._data.setConstant(pad_val);
        int m = source.capacity();
        for (int i = 0; i < nr * nc; i++) r._data[i] = (i < m) ? source.data()[i] : pad_val;
        return r;
    } else {
        if (shape.size() < 2) return arr<T, 2>(source.data(), {1, 1});
        auto sit = shape.begin();
        int nr = *sit++, nc = *sit++;
        arr<T, 2> r; r._dims = {nr, nc}; r._data.resize(nr * nc);
        auto oit = arg3.begin();
        int o1 = *oit++;
        int o2 = *oit;
        int m = source.capacity();
        int idx = 0;
        for (int c = 0; c < nc; c++)
            for (int rw = 0; rw < nr; rw++) {
                int fi = (o1 == 1 ? rw : c) + (o1 == 1 ? c : rw) * (o1 == 1 ? nr : nc);
                int cm = (o2 == 1 ? rw : c) + (o2 == 1 ? c : rw) * (o2 == 1 ? nr : nc);
                r._data[idx++] = (fi < m) ? source.data()[fi] : T(0);
            }
        return r;
    }
}
// PAD overload for non-init_list<int> pad types (e.g., init_list<double> for
// real source, or scalar pad).  SFINAE-disabled for init_list<int> to avoid
// ambiguity with the combined dispatch overload above.
template<typename T, typename P,
         std::enable_if_t<!std::is_same_v<std::decay_t<P>, std::initializer_list<int>>, int> = 0>
inline arr<T, 2> reshape(const arr<T, 1>& source, std::initializer_list<int> shape, P pad) {
    if (shape.size() < 2) return arr<T, 2>(source.data(), {1, 1});
    auto it = shape.begin();
    int nr = *it++, nc = *it++;
    arr<T, 2> r; r._dims = {nr, nc}; r._data.resize(nr * nc); r._data.setConstant(static_cast<T>(pad));
    int m = source.capacity();
    for (int i = 0; i < nr * nc; i++) r._data[i] = (i < m) ? source.data()[i] : static_cast<T>(pad);
    return r;
}

// initializer_list overloads — accept array constructor syntax directly
template<typename T>
inline arr<T, 2> reshape(std::initializer_list<T> source, std::initializer_list<int> shape) {
    arr<T, 1> src(std::array<int, 1>{static_cast<int>(source.size())});
    src = source;
    return reshape(static_cast<const arr<T, 1>&>(src), shape);
}
template<typename T>
inline arr<T, 2> reshape(std::initializer_list<T> source, const arr<int, 1>& shape) {
    arr<T, 1> src(std::array<int, 1>{static_cast<int>(source.size())});
    src = source;
    return reshape(static_cast<const arr<T, 1>&>(src), shape);
}
template<typename T>
inline arr<T, 2> reshape(std::initializer_list<T> source, std::initializer_list<int> shape,
                          std::initializer_list<int> arg3) {
    arr<T, 1> src(std::array<int, 1>{static_cast<int>(source.size())});
    src = source;
    return reshape(static_cast<const arr<T, 1>&>(src), shape, arg3);
}
template<typename T, typename P,
         std::enable_if_t<!std::is_same_v<std::decay_t<P>, std::initializer_list<int>>, int> = 0>
inline arr<T, 2> reshape(std::initializer_list<T> source, std::initializer_list<int> shape, P pad) {
    arr<T, 1> src(std::array<int, 1>{static_cast<int>(source.size())});
    src = source;
    return reshape(static_cast<const arr<T, 1>&>(src), shape, pad);
}

// ── SIZEOF — storage size of an array ───────────────────────────
template<typename T, int N>
inline size_t size_of(const arr<T, N>& a) {
    return static_cast<size_t>(a.size()) * sizeof(T);
}

} // namespace f2c
