// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — native-Fortran array descriptor binding
//
// When a MODULE that DEFINES an ALLOCATABLE (or POINTER) deferred-shape
// array stays native Fortran in a mixed build, the module's linker symbol
// is a compiler-specific *array descriptor* ("dope vector") — NOT a flat
// data buffer.  A whole-array / subscript reference to that variable must
// therefore go through the descriptor's base address, per-dimension lower
// bounds and strides.
//
// This POD struct mirrors the descriptor memory layout byte-for-byte for
// the two supported compilers, so a generated
//   ``extern f2c::fortran_array<f2c_r8, 2> F2C_ABI_MODULE(mod, me);``
// aliases the very object the native Fortran module defines.  It exposes
// Fortran-style 1-based ``operator()`` and a contiguous ``fill``, keeping
// the generated C++ as close to the original Fortran as possible:
//   Fortran:  me(i, j) = x;      me(:,:) = 0.0d0
//   C++:      me(i, j) = x;      me.fill(0.0e0);
//
// Layouts (verified against gfortran 13 / ifx 2021 emitted objects):
//   gfortran : {void* data; ptrdiff_t offset; dtype(16B); ptrdiff_t span;
//               {ptrdiff_t stride, lbound, ubound}[rank]}   header = 40B
//   ifx      : {void* base_addr; size_t elem_len; 4×ptrdiff_t header;
//               {ptrdiff_t extent, stride_bytes, lower_bound}[rank]}
//               header = 48B
//   dim entry = 24B either way; element access in BOTH is
//     data[ Σ_k (idx_k - lbound_k) * stride_elems_k ]   (1-based idx_k)
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstddef>

namespace f2c {

template <typename T, int Rank>
struct fortran_array {
#ifdef F2C_ABI_IFORT
    // ── Intel ifort/ifx descriptor ──────────────────────────────
    void*      base_addr;
    size_t     elem_len;
    ptrdiff_t  _reserved0;
    ptrdiff_t  _flags;
    ptrdiff_t  _rank;
    ptrdiff_t  _type;
    struct dim_t { ptrdiff_t extent, stride_bytes, lower_bound; } dim[Rank];
#else
    // ── gfortran descriptor ─────────────────────────────────────
    void*      data;
    ptrdiff_t  offset;
    struct dtype_t {
        size_t elem_len;
        int version;
        signed char rank;
        signed char type;
        signed short attribute;
    } dtype;
    ptrdiff_t  span;
    struct dim_t { ptrdiff_t stride, lbound, ubound; } dim[Rank];
#endif

    // ── Compiler-specific field access (single unified formula below) ──
    void* _data_ptr() const {
#ifdef F2C_ABI_IFORT
        return base_addr;
#else
        return data;
#endif
    }
    ptrdiff_t _lbound(int k) const {
#ifdef F2C_ABI_IFORT
        return dim[k].lower_bound;
#else
        return dim[k].lbound;
#endif
    }
    ptrdiff_t _extent(int k) const {
#ifdef F2C_ABI_IFORT
        return dim[k].extent;
#else
        return dim[k].ubound - dim[k].lbound + 1;
#endif
    }
    ptrdiff_t _stride_elems(int k) const {
#ifdef F2C_ABI_IFORT
        return dim[k].stride_bytes / (ptrdiff_t)elem_len;
#else
        return dim[k].stride;
#endif
    }

    // ── Typed accessors ─────────────────────────────────────────
    T* base() const { return static_cast<T*>(_data_ptr()); }

    ptrdiff_t size() const {
        ptrdiff_t n = 1;
        for (int k = 0; k < Rank; ++k) n *= _extent(k);
        return n;
    }

    // Whole-array assignment: me(:,:) = v  →  me.fill(v).
    // A directly-allocated module array is contiguous column-major storage,
    // so base()[0 .. size()-1] covers every element in Fortran order.
    void fill(const T& v) {
        T* b = base();
        ptrdiff_t n = size();
        for (ptrdiff_t i = 0; i < n; ++i) b[i] = v;
    }

    // Fortran-style 1-based element access.
    T& operator()(int i1) {
        return base()[(i1 - _lbound(0)) * _stride_elems(0)];
    }
    const T& operator()(int i1) const {
        return base()[(i1 - _lbound(0)) * _stride_elems(0)];
    }
    T& operator()(int i1, int i2) {
        return base()[(i1 - _lbound(0)) * _stride_elems(0)
                    + (i2 - _lbound(1)) * _stride_elems(1)];
    }
    const T& operator()(int i1, int i2) const {
        return base()[(i1 - _lbound(0)) * _stride_elems(0)
                    + (i2 - _lbound(1)) * _stride_elems(1)];
    }
    T& operator()(int i1, int i2, int i3) {
        return base()[(i1 - _lbound(0)) * _stride_elems(0)
                    + (i2 - _lbound(1)) * _stride_elems(1)
                    + (i3 - _lbound(2)) * _stride_elems(2)];
    }
    const T& operator()(int i1, int i2, int i3) const {
        return base()[(i1 - _lbound(0)) * _stride_elems(0)
                    + (i2 - _lbound(1)) * _stride_elems(1)
                    + (i3 - _lbound(2)) * _stride_elems(2)];
    }
    T& operator()(int i1, int i2, int i3, int i4) {
        return base()[(i1 - _lbound(0)) * _stride_elems(0)
                    + (i2 - _lbound(1)) * _stride_elems(1)
                    + (i3 - _lbound(2)) * _stride_elems(2)
                    + (i4 - _lbound(3)) * _stride_elems(3)];
    }
    const T& operator()(int i1, int i2, int i3, int i4) const {
        return base()[(i1 - _lbound(0)) * _stride_elems(0)
                    + (i2 - _lbound(1)) * _stride_elems(1)
                    + (i3 - _lbound(2)) * _stride_elems(2)
                    + (i4 - _lbound(3)) * _stride_elems(3)];
    }
    T& operator()(int i1, int i2, int i3, int i4, int i5) {
        return base()[(i1 - _lbound(0)) * _stride_elems(0)
                    + (i2 - _lbound(1)) * _stride_elems(1)
                    + (i3 - _lbound(2)) * _stride_elems(2)
                    + (i4 - _lbound(3)) * _stride_elems(3)
                    + (i5 - _lbound(4)) * _stride_elems(4)];
    }
    const T& operator()(int i1, int i2, int i3, int i4, int i5) const {
        return base()[(i1 - _lbound(0)) * _stride_elems(0)
                    + (i2 - _lbound(1)) * _stride_elems(1)
                    + (i3 - _lbound(2)) * _stride_elems(2)
                    + (i4 - _lbound(3)) * _stride_elems(3)
                    + (i5 - _lbound(4)) * _stride_elems(4)];
    }
    T& operator()(int i1, int i2, int i3, int i4, int i5, int i6) {
        return base()[(i1 - _lbound(0)) * _stride_elems(0)
                    + (i2 - _lbound(1)) * _stride_elems(1)
                    + (i3 - _lbound(2)) * _stride_elems(2)
                    + (i4 - _lbound(3)) * _stride_elems(3)
                    + (i5 - _lbound(4)) * _stride_elems(4)
                    + (i6 - _lbound(5)) * _stride_elems(5)];
    }
    const T& operator()(int i1, int i2, int i3, int i4, int i5, int i6) const {
        return base()[(i1 - _lbound(0)) * _stride_elems(0)
                    + (i2 - _lbound(1)) * _stride_elems(1)
                    + (i3 - _lbound(2)) * _stride_elems(2)
                    + (i4 - _lbound(3)) * _stride_elems(3)
                    + (i5 - _lbound(4)) * _stride_elems(4)
                    + (i6 - _lbound(5)) * _stride_elems(5)];
    }
};

} // namespace f2c
