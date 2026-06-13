// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — Array Intrinsic Functions
//
// Fortran 90 array intrinsics operating on arr1d/2d/3d.
// Includes: SUM, PRODUCT, MAXVAL, MINVAL, MAXLOC, MINLOC,
//           DOT_PRODUCT, MATMUL, TRANSPOSE, ANY, ALL, COUNT,
//           CSHIFT, EOSHIFT, PACK, UNPACK, RESHAPE.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include "array.h"
#include <cmath>
#include <cstring>
#include <algorithm>
#include <limits>

namespace f2c {

// ── ABS(array) — element-wise absolute value ────────────────────
// Returns an owning arr1d<T> with the absolute values of each element.
template<typename T, std::size_t N>
inline arr1d<T> abs(const T (&arr)[N]) {
    arr1d<T> result;
    result.allocate(static_cast<f2c_integer>(N));
    for (f2c_integer i = 0; i < static_cast<f2c_integer>(N); i++) {
        result.data[i] = f2c::abs(arr[i]);
    }
    return result;
}

// ── SUM ─────────────────────────────────────────────────────────

// Raw C array overload (e.g. local fixed-size arrays, data_var<T> arrays)
template<typename T, std::size_t N>
inline T sum(const T (&arr)[N]) {
    T s = T(0);
    for (std::size_t i = 0; i < N; i++) {
        s += arr[i];
    }
    return s;
}

template<typename T>
T sum(const arr1d<T>& arr) {
    T s = T(0);
    for (f2c_integer i = 0; i < arr.extent; i++) {
        s += arr.data[static_cast<size_t>(i) * arr.stride];
    }
    return s;
}

template<typename T>
arr1d<T> sum_dim1(const arr2d<T>& arr) {
    // Sum over dimension 1: result is 1D of size ext2
    arr1d<T> result;
    result.allocate(arr.ext2);
    for (f2c_integer j = 0; j < arr.ext2; j++) {
        T s = T(0);
        for (f2c_integer i = 0; i < arr.ext1; i++) {
            s += arr.data[i * arr.s1 + j * arr.s2];
        }
        result.data[j] = s;
    }
    return result;
}

template<typename T>
arr1d<T> sum_dim2(const arr2d<T>& arr) {
    arr1d<T> result;
    result.allocate(arr.ext1);
    for (f2c_integer i = 0; i < arr.ext1; i++) {
        T s = T(0);
        for (f2c_integer j = 0; j < arr.ext2; j++) {
            s += arr.data[i * arr.s1 + j * arr.s2];
        }
        result.data[i] = s;
    }
    return result;
}

// ── PRODUCT ──────────────────────────────────────────────────────

template<typename T>
T product(const arr1d<T>& arr) {
    T p = T(1);
    for (f2c_integer i = 0; i < arr.extent; i++) {
        p *= arr.data[static_cast<size_t>(i) * arr.stride];
    }
    return p;
}

// Raw C array overload for product
template<typename T, std::size_t N>
inline T product(const T (&arr)[N]) {
    T p = T(1);
    for (std::size_t i = 0; i < N; i++) {
        p *= arr[i];
    }
    return p;
}

// ── MAXVAL / MINVAL ─────────────────────────────────────────────

template<typename T>
T maxval(const arr1d<T>& arr) {
    if (arr.extent == 0) return -std::numeric_limits<T>::max();
    T m = arr.data[0];
    for (f2c_integer i = 1; i < arr.extent; i++) {
        T v = arr.data[static_cast<size_t>(i) * arr.stride];
        if (v > m) m = v;
    }
    return m;
}

template<typename T>
T minval(const arr1d<T>& arr) {
    if (arr.extent == 0) return std::numeric_limits<T>::max();
    T m = arr.data[0];
    for (f2c_integer i = 1; i < arr.extent; i++) {
        T v = arr.data[static_cast<size_t>(i) * arr.stride];
        if (v < m) m = v;
    }
    return m;
}

// Raw C array overload for minval
template<typename T, std::size_t N>
inline T minval(const T (&arr)[N]) {
    if (N == 0) return std::numeric_limits<T>::max();
    T m = arr[0];
    for (std::size_t i = 1; i < N; i++) {
        if (arr[i] < m) m = arr[i];
    }
    return m;
}

// ── MAXLOC / MINLOC ─────────────────────────────────────────────
// Returns 1-based index.

template<typename T>
f2c_integer maxloc(const arr1d<T>& arr) {
    if (arr.extent == 0) return 1;
    T m = arr.data[0];
    f2c_integer pos = 1;
    for (f2c_integer i = 1; i < arr.extent; i++) {
        T v = arr.data[static_cast<size_t>(i) * arr.stride];
        if (v > m) { m = v; pos = i + 1; }
    }
    return pos;
}

// Raw C array overload for maxloc (returns 1-based index)
template<typename T, std::size_t N>
inline f2c_integer maxloc(const T (&arr)[N]) {
    if (N == 0) return 1;
    T m = arr[0];
    f2c_integer pos = 1;
    for (std::size_t i = 1; i < N; i++) {
        if (arr[i] > m) { m = arr[i]; pos = static_cast<f2c_integer>(i) + 1; }
    }
    return pos;
}

template<typename T>
f2c_integer minloc(const arr1d<T>& arr) {
    if (arr.extent == 0) return 1;
    T m = arr.data[0];
    f2c_integer pos = 1;
    for (f2c_integer i = 1; i < arr.extent; i++) {
        T v = arr.data[static_cast<size_t>(i) * arr.stride];
        if (v < m) { m = v; pos = i + 1; }
    }
    return pos;
}

// Raw C array overload for minloc (returns 1-based index)
template<typename T, std::size_t N>
inline f2c_integer minloc(const T (&arr)[N]) {
    if (N == 0) return 1;
    T m = arr[0];
    f2c_integer pos = 1;
    for (std::size_t i = 1; i < N; i++) {
        if (arr[i] < m) { m = arr[i]; pos = static_cast<f2c_integer>(i) + 1; }
    }
    return pos;
}

// ── DOT_PRODUCT ─────────────────────────────────────────────────

template<typename T>
T dot_product(const arr1d<T>& a, const arr1d<T>& b) {
    T s = T(0);
    f2c_integer n = a.extent < b.extent ? a.extent : b.extent;
    for (f2c_integer i = 0; i < n; i++) {
        s += a.data[i * a.stride] * b.data[i * b.stride];
    }
    return s;
}

// Raw C array overload for convenience (e.g. local fixed-size arrays)
template<typename T, std::size_t N1, std::size_t N2>
inline T dot_product(const T (&a)[N1], const T (&b)[N2]) {
    T s = T(0);
    std::size_t n = N1 < N2 ? N1 : N2;
    for (std::size_t i = 0; i < n; i++) {
        s += a[i] * b[i];
    }
    return s;
}

// ── MATMUL ──────────────────────────────────────────────────────
// C(m,n) = A(m,k) * B(k,n) — all column-major.

template<typename T>
arr2d<T> matmul(const arr2d<T>& a, const arr2d<T>& b) {
    f2c_integer m = a.ext1;  // rows of A
    f2c_integer k = a.ext2;  // cols of A = rows of B
    f2c_integer n = b.ext2;  // cols of B
    // Note: Fortran MATMUL: A(m,k) * B(k,n) where
    // A's first dim = m, second = k; B's first dim = k, second = n

    arr2d<T> c;
    c.allocate(m, n);

    for (f2c_integer j = 0; j < n; j++) {        // columns of C
        for (f2c_integer i = 0; i < m; i++) {     // rows of C
            T s{};
            for (f2c_integer p = 0; p < k; p++) {
                // A(i,p) = data[i*s1 + p*s2], B(p,j) = data[p*b.s1 + j*b.s2]
                s = s + a.data[i * a.s1 + p * a.s2]
                       * b.data[p * b.s1 + j * b.s2];
            }
            // C(i,j) in column-major: c.data[i*c.s1 + j*c.s2]
            c.data[i * c.s1 + j * c.s2] = s;
        }
    }
    return c;
}

// ── TRANSPOSE ───────────────────────────────────────────────────

template<typename T>
arr2d<T> transpose(const arr2d<T>& a) {
    arr2d<T> result;
    result.allocate(a.ext2, a.ext1);  // swapped extents
    for (f2c_integer i = 0; i < a.ext1; i++) {
        for (f2c_integer j = 0; j < a.ext2; j++) {
            // result(j,i) = a(i,j)
            result.data[j * result.s1 + i * result.s2]
                = a.data[i * a.s1 + j * a.s2];
        }
    }
    return result;
}

// ── ANY / ALL / COUNT — logical array reductions ────────────────

inline bool any(const arr1d<bool>& mask) {
    for (f2c_integer i = 0; i < mask.extent; i++) {
        if (mask.data[i]) return true;
    }
    return false;
}

inline bool all(const arr1d<bool>& mask) {
    for (f2c_integer i = 0; i < mask.extent; i++) {
        if (!mask.data[i]) return false;
    }
    return true;
}

inline f2c_integer count(const arr1d<bool>& mask) {
    f2c_integer c = 0;
    for (f2c_integer i = 0; i < mask.extent; i++) {
        if (mask.data[i]) c++;
    }
    return c;
}

// Also support f2c_logical arrays (int32_t, nonzero = true)
inline bool any_logical(const arr1d<f2c_logical>& mask) {
    for (f2c_integer i = 0; i < mask.extent; i++) {
        if (mask.data[i]) return true;
    }
    return false;
}
inline bool all_logical(const arr1d<f2c_logical>& mask) {
    for (f2c_integer i = 0; i < mask.extent; i++) {
        if (!mask.data[i]) return false;
    }
    return true;
}
inline f2c_integer count_logical(const arr1d<f2c_logical>& mask) {
    f2c_integer c = 0;
    for (f2c_integer i = 0; i < mask.extent; i++) {
        if (mask.data[i]) c++;
    }
    return c;
}

// ── CSHIFT ──────────────────────────────────────────────────────
// Circular shift of array elements.

template<typename T>
arr1d<T> cshift(const arr1d<T>& arr, f2c_integer shift) {
    arr1d<T> result;
    result.allocate(arr.extent);
    f2c_integer n = arr.extent;
    if (n == 0) return result;

    // Normalize shift to [0, n)
    shift = shift % n;
    if (shift < 0) shift += n;

    for (f2c_integer i = 0; i < n; i++) {
        f2c_integer src = (i + shift) % n;
        result.data[i] = arr.data[src * arr.stride];
    }
    return result;
}

// ── EOSHIFT ─────────────────────────────────────────────────────
// End-off shift: shift elements, fill with boundary value.

template<typename T>
arr1d<T> eoshift(const arr1d<T>& arr, f2c_integer shift,
                     T boundary = T(0)) {
    arr1d<T> result;
    result.allocate(arr.extent);
    f2c_integer n = arr.extent;

    for (f2c_integer i = 0; i < n; i++) {
        f2c_integer src = i + shift;
        if (src >= 0 && src < n) {
            result.data[i] = arr.data[src * arr.stride];
        } else {
            result.data[i] = boundary;
        }
    }
    return result;
}

// ── PACK ────────────────────────────────────────────────────────
// Pack elements where mask is true into a 1D array.

template<typename T>
arr1d<T> pack(const arr1d<T>& arr, const arr1d<bool>& mask) {
    f2c_integer n = arr.extent < mask.extent ? arr.extent : mask.extent;

    // First pass: count
    f2c_integer cnt = 0;
    for (f2c_integer i = 0; i < n; i++) {
        if (mask.data[i]) cnt++;
    }

    arr1d<T> result;
    result.allocate(cnt);

    // Second pass: fill
    f2c_integer j = 0;
    for (f2c_integer i = 0; i < n; i++) {
        if (mask.data[i]) {
            result.data[j++] = arr.data[i * arr.stride];
        }
    }
    return result;
}

// ── UNPACK ──────────────────────────────────────────────────────
// Unpack 1D vector into array under mask control.

template<typename T>
arr2d<T> unpack(const arr1d<T>& vec,
                    const arr2d<bool>& mask,
                    const arr2d<T>& field) {
    arr2d<T> result;
    result.allocate(mask.ext1, mask.ext2);

    f2c_integer vi = 0;
    for (f2c_integer j = 0; j < mask.ext2; j++) {
        for (f2c_integer i = 0; i < mask.ext1; i++) {
            bool m = mask.data[i * mask.s1 + j * mask.s2];
            if (m && vi < vec.extent) {
                result.data[i * result.s1 + j * result.s2]
                    = vec.data[vi * vec.stride];
                vi++;
            } else {
                result.data[i * result.s1 + j * result.s2]
                    = field.data[i * field.s1 + j * field.s2];
            }
        }
    }
    return result;
}

// ── RESHAPE ─────────────────────────────────────────────────────
// Reshape a 1D source into 2D (column-major fill order).

template<typename T>
arr2d<T> reshape(const arr1d<T>& src,
                     f2c_integer d1, f2c_integer d2) {
    arr2d<T> result;
    result.allocate(d1, d2);

    f2c_integer total = d1 * d2;
    f2c_integer n = src.extent < total ? src.extent : total;

    // Column-major fill: iterate columns first, then rows
    for (f2c_integer j = 0; j < d2; j++) {
        for (f2c_integer i = 0; i < d1; i++) {
            f2c_integer src_idx = i + j * d1;  // column-major linear index
            if (src_idx < n) {
                result.data[i * result.s1 + j * result.s2]
                    = src.data[src_idx * src.stride];
            } else {
                result.data[i * result.s1 + j * result.s2] = T(0);
            }
        }
    }
    return result;
}

// RESHAPE with PAD value
template<typename T>
arr2d<T> reshape(const arr1d<T>& src,
                     f2c_integer d1, f2c_integer d2,
                     f2c_integer pad_value) {
    arr2d<T> result;
    result.allocate(d1, d2);

    f2c_integer total = d1 * d2;
    f2c_integer n = src.extent < total ? src.extent : total;

    for (f2c_integer j = 0; j < d2; j++) {
        for (f2c_integer i = 0; i < d1; i++) {
            f2c_integer src_idx = i + j * d1;
            if (src_idx < n) {
                result.data[i * result.s1 + j * result.s2]
                    = src.data[src_idx * src.stride];
            } else {
                result.data[i * result.s1 + j * result.s2] = static_cast<T>(pad_value);
            }
        }
    }
    return result;
}

// RESHAPE with ORDER only (no PAD)
template<typename T>
arr2d<T> reshape(const arr1d<T>& src,
                     f2c_integer d1, f2c_integer d2,
                     f2c_integer o1, f2c_integer o2) {
    arr2d<T> result;
    result.allocate(d1, d2);

    f2c_integer total = d1 * d2;
    f2c_integer n = src.extent < total ? src.extent : total;

    // Fortran ORDER=(/o1, o2/): o1 is the first subscript to vary (fastest),
    // o2 is the last subscript to vary (slowest).
    // So: slowest-varying dimension = o2, fastest-varying = o1.
    // In C: outer loop = slowest-varying, inner loop = fastest-varying.
    f2c_integer outer_ext = (o2 == 1) ? d1 : d2;
    f2c_integer inner_ext = (o1 == 1) ? d1 : d2;

    f2c_integer src_idx = 0;
    for (f2c_integer outer = 0; outer < outer_ext; outer++) {
        for (f2c_integer inner = 0; inner < inner_ext; inner++) {
            // ci (dim1) is inner (fast) if o1(1)==1, else outer (slow)
            // cj (dim2) is inner (fast) if o1(2)==2, else outer (slow)
            f2c_integer ci = (o1 == 1) ? inner : outer;
            f2c_integer cj = (o1 == 2) ? inner : outer;
            if (src_idx < n) {
                result.data[ci * result.s1 + cj * result.s2]
                    = src.data[src_idx * src.stride];
            } else {
                result.data[ci * result.s1 + cj * result.s2] = T(0);
            }
            src_idx++;
        }
    }
    return result;
}

// RESHAPE with PAD and ORDER
template<typename T>
arr2d<T> reshape(const arr1d<T>& src,
                     f2c_integer d1, f2c_integer d2,
                     f2c_integer pad_value,
                     f2c_integer o1, f2c_integer o2) {
    arr2d<T> result;
    result.allocate(d1, d2);

    f2c_integer total = d1 * d2;
    f2c_integer n = src.extent < total ? src.extent : total;

    // Fortran ORDER=(/o1, o2/): o1 is fastest-varying, o2 is slowest-varying.
    f2c_integer outer_ext = (o2 == 1) ? d1 : d2;
    f2c_integer inner_ext = (o1 == 1) ? d1 : d2;

    f2c_integer src_idx = 0;
    for (f2c_integer outer = 0; outer < outer_ext; outer++) {
        for (f2c_integer inner = 0; inner < inner_ext; inner++) {
            f2c_integer ci = (o1 == 1) ? inner : outer;
            f2c_integer cj = (o1 == 2) ? inner : outer;
            if (src_idx < n) {
                result.data[ci * result.s1 + cj * result.s2]
                    = src.data[src_idx * src.stride];
            } else {
                result.data[ci * result.s1 + cj * result.s2] = static_cast<T>(pad_value);
            }
            src_idx++;
        }
    }
    return result;
}

// ── SIZE (raw C array) ──────────────────────────────────────────

template<typename T, std::size_t N>
inline f2c_integer size(const T (&)[N]) {
    return static_cast<f2c_integer>(N);
}

// ── ANY / ALL / COUNT — f2c_logical raw C array overloads ───────

template<std::size_t N>
inline bool any(const f2c_logical (&mask)[N]) {
    for (std::size_t i = 0; i < N; i++) {
        if (mask[i]) return true;
    }
    return false;
}

template<std::size_t N>
inline bool all(const f2c_logical (&mask)[N]) {
    for (std::size_t i = 0; i < N; i++) {
        if (!mask[i]) return false;
    }
    return true;
}

template<std::size_t N>
inline f2c_integer count(const f2c_logical (&mask)[N]) {
    f2c_integer c = 0;
    for (std::size_t i = 0; i < N; i++) {
        if (mask[i]) c++;
    }
    return c;
}

// ── CSHIFT / EOSHIFT — raw C array overloads ────────────────────

template<typename T, std::size_t N>
inline arr1d<T> cshift(const T (&arr)[N], f2c_integer shift) {
    arr1d<T> result;
    result.allocate(static_cast<f2c_integer>(N));
    if (N == 0) return result;
    // Normalize shift to [0, N)
    shift = shift % static_cast<f2c_integer>(N);
    if (shift < 0) shift += static_cast<f2c_integer>(N);
    for (f2c_integer i = 0; i < static_cast<f2c_integer>(N); i++) {
        f2c_integer src = (i + shift) % static_cast<f2c_integer>(N);
        result.data[i] = arr[static_cast<std::size_t>(src)];
    }
    return result;
}

template<typename T, std::size_t N>
inline arr1d<T> eoshift(const T (&arr)[N], f2c_integer shift,
                        T boundary = T(0)) {
    arr1d<T> result;
    result.allocate(static_cast<f2c_integer>(N));
    for (f2c_integer i = 0; i < static_cast<f2c_integer>(N); i++) {
        f2c_integer src = i + shift;
        if (src >= 0 && src < static_cast<f2c_integer>(N)) {
            result.data[i] = arr[static_cast<std::size_t>(src)];
        } else {
            result.data[i] = boundary;
        }
    }
    return result;
}

// ── PACK ────────────────────────────────────────────────────────

// Mixed: raw C array + arr1d<f2c_logical> mask (BinaryOp result)
template<typename T, std::size_t N>
inline arr1d<T> pack(const T (&arr)[N], const arr1d<f2c_logical>& mask) {
    f2c_integer n = static_cast<f2c_integer>(N) < mask.extent ? static_cast<f2c_integer>(N) : mask.extent;
    f2c_integer cnt = 0;
    for (f2c_integer i = 0; i < n; i++) {
        if (mask[i]) cnt++;
    }
    arr1d<T> result;
    result.allocate(cnt);
    f2c_integer j = 0;
    for (f2c_integer i = 0; i < n; i++) {
        if (mask[i]) {
            result.data[j++] = arr[static_cast<std::size_t>(i)];
        }
    }
    return result;
}

// arr1d mask overload (used when BinaryOp wraps mask in arr1d)
template<typename T>
inline arr1d<T> pack(const arr1d<T>& arr, const arr1d<f2c_logical>& mask) {
    f2c_integer n = arr.extent < mask.extent ? arr.extent : mask.extent;
    f2c_integer cnt = 0;
    for (f2c_integer i = 0; i < n; i++) {
        if (mask[i]) cnt++;
    }
    arr1d<T> result;
    result.allocate(cnt);
    f2c_integer j = 0;
    for (f2c_integer i = 0; i < n; i++) {
        if (mask[i]) {
            result.data[j++] = arr[i];
        }
    }
    return result;
}

// Raw C array overloads
template<typename T, std::size_t N>
inline arr1d<T> pack(const T (&arr)[N], const f2c_logical (&mask)[N]) {
    // First pass: count
    f2c_integer cnt = 0;
    for (std::size_t i = 0; i < N; i++) {
        if (mask[i]) cnt++;
    }
    arr1d<T> result;
    result.allocate(cnt);
    // Second pass: fill
    f2c_integer j = 0;
    for (std::size_t i = 0; i < N; i++) {
        if (mask[i]) {
            result.data[j++] = arr[i];
        }
    }
    return result;
}

// ── UNPACK — arr1d overloads (used when BinaryOp wraps mask etc.) ─
// 1-D UNPACK: vector → result shaped like mask, field as scalar/array.
template<typename T, typename S>
inline arr1d<T> unpack(const arr1d<T>& vector, const arr1d<f2c_logical>& mask, S field) {
    arr1d<T> result;
    result.allocate(mask.extent);
    f2c_integer vi = 0;
    for (f2c_integer i = 0; i < mask.extent; i++) {
        if (mask[i].val && vi < vector.extent) {
            result[i] = vector[vi++];
        } else {
            result[i] = static_cast<T>(field);
        }
    }
    return result;
}

} // namespace f2c
