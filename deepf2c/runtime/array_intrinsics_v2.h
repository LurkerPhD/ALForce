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
    arr<T, N> r; r._data = a._data.array().abs().matrix(); r._dims = a._dims; return r;
}

// ── SUM ─────────────────────────────────────────────────────────
template<typename T, int N> inline T sum(const arr<T, N>& a) { return a._data.sum(); }
template<typename T, int N> inline T sum(const arr_view<T, N>& a) {
    T s = T(0); for (int i = 0; i < a._total; i++) s += a._ptr[i]; return s;
}

// ── PRODUCT ─────────────────────────────────────────────────────
template<typename T, int N> inline T product(const arr<T, N>& a) { return a._data.prod(); }
template<typename T, int N> inline T product(const arr_view<T, N>& a) {
    T p = T(1); for (int i = 0; i < a._total; i++) p *= a._ptr[i]; return p;
}

// ── MAXVAL / MINVAL ─────────────────────────────────────────────
template<typename T, int N> inline T maxval(const arr<T, N>& a) { return a._data.maxCoeff(); }
template<typename T, int N> inline T minval(const arr<T, N>& a) { return a._data.minCoeff(); }

// ── MAXLOC / MINLOC (Fortran: 1-based) ──────────────────────────
template<typename T, int N> inline f2c_integer maxloc(const arr<T, N>& a) {
    Eigen::Index idx; a._data.maxCoeff(&idx); return static_cast<f2c_integer>(idx + 1);
}
template<typename T, int N> inline f2c_integer minloc(const arr<T, N>& a) {
    Eigen::Index idx; a._data.minCoeff(&idx); return static_cast<f2c_integer>(idx + 1);
}

// ── SIZE ────────────────────────────────────────────────────────
template<typename T, int N> inline f2c_integer size(const arr<T, N>& a, int dim = 0) {
    return dim > 0 ? a._dims[dim - 1] : a._data.size();
}

// ── DOT_PRODUCT ─────────────────────────────────────────────────
template<typename T, int N>
inline T dot_product(const arr<T, N>& a, const arr<T, N>& b) { return a._data.dot(b._data); }

// ── MATMUL ──────────────────────────────────────────────────────
template<typename T>
inline arr<T, 2> matmul(const arr<T, 2>& a, const arr<T, 2>& b) {
    using Mat = Eigen::Matrix<T, Eigen::Dynamic, Eigen::Dynamic, Eigen::ColMajor>;
    Eigen::Map<const Mat> am(a._data.data(), a._dims[0], a._dims[1]);
    Eigen::Map<const Mat> bm(b._data.data(), b._dims[0], b._dims[1]);
    Mat cm = am * bm;
    arr<T, 2> r; r._data = Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(cm.data(), cm.size());
    r._dims = {cm.rows(), cm.cols()}; return r;
}

// ── TRANSPOSE ───────────────────────────────────────────────────
template<typename T>
inline arr<T, 2> transpose(const arr<T, 2>& a) {
    using Mat = Eigen::Matrix<T, Eigen::Dynamic, Eigen::Dynamic, Eigen::ColMajor>;
    Eigen::Map<const Mat> am(a._data.data(), a._dims[0], a._dims[1]);
    Mat tm = am.transpose();
    arr<T, 2> r; r._data = Eigen::Map<const Eigen::Matrix<T, Eigen::Dynamic, 1>>(tm.data(), tm.size());
    r._dims = {tm.rows(), tm.cols()}; return r;
}

// ── ANY / ALL / COUNT ───────────────────────────────────────────
template<int N> inline bool any(const arr<f2c_logical, N>& a) { return a._data.any(); }
template<int N> inline bool all(const arr<f2c_logical, N>& a) { return a._data.all(); }
template<int N> inline f2c_integer count(const arr<f2c_logical, N>& a) { return a._data.count(); }

// ── CSHIFT (circular shift) ─────────────────────────────────────
template<typename T>
inline arr<T, 1> cshift(const arr<T, 1>& a, f2c_integer shift) {
    arr<T, 1> r; r._dims = a._dims; r._data.resize(a._data.size());
    f2c_integer n = static_cast<f2c_integer>(a._data.size());
    shift = ((shift % n) + n) % n;
    for (f2c_integer i = 0; i < n; i++) r._data[i] = a._data[(i + shift) % n];
    return r;
}

// ── EOSHIFT (end-off shift) ─────────────────────────────────────
template<typename T>
inline arr<T, 1> eoshift(const arr<T, 1>& a, f2c_integer shift) {
    arr<T, 1> r; r._dims = a._dims; r._data.resize(a._data.size()); r._data.setZero();
    f2c_integer n = static_cast<f2c_integer>(a._data.size());
    if (shift > 0 && shift < n)
        for (f2c_integer i = 0; i < n - shift; i++) r._data[i] = a._data[i + shift];
    else if (shift < 0 && -shift < n)
        for (f2c_integer i = -shift; i < n; i++) r._data[i] = a._data[i - (-shift)];
    else if (shift == 0) r._data = a._data;
    return r;
}

// ── PACK (masked selection) ─────────────────────────────────────
template<typename T>
inline arr<T, 1> pack(const arr<T, 1>& a, const arr<f2c_logical, 1>& mask) {
    f2c_integer cnt = 0;
    for (f2c_integer i = 0; i < a._data.size(); i++) if (mask._data[i]) cnt++;
    arr<T, 1> r; r._dims = {cnt}; r._data.resize(cnt);
    f2c_integer j = 0;
    for (f2c_integer i = 0; i < a._data.size(); i++) if (mask._data[i]) r._data[j++] = a._data[i];
    return r;
}

// ── UNPACK (scatter with fill) ─────────────────────────────────
template<typename T, typename S, std::enable_if_t<std::is_arithmetic_v<S>, int> = 0>
inline arr<T, 1> unpack(const arr<T, 1>& vec, const arr<f2c_logical, 1>& mask, S fill_val) {
    T fill = static_cast<T>(fill_val);
    arr<T, 1> r; r._dims = mask._dims; r._data.resize(mask._data.size()); r._data.setConstant(fill);
    f2c_integer j = 0;
    for (f2c_integer i = 0; i < mask._data.size(); i++) if (mask._data[i]) r._data[i] = vec._data[j++];
    return r;
}

// ── POW_INT (element-wise integer power for arrays) ───────────
template<typename T, int N>
inline arr<T, N> pow_int(const arr<T, N>& a, f2c_integer m) {
    arr<T, N> r; r._dims = a._dims; r._data.resize(a._data.size());
    for (f2c_integer i = 0; i < a._data.size(); i++) {
        r._data[i] = f2c::pow_int(a._data[i], m);
    }
    return r;
}

} // namespace f2c
