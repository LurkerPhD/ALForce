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
//
// ── Relationship to f2c::arr (array_v2.h) — intentional, not redundancy ──
// ``f2c::arr`` is the contiguous owning/static array type used for converted
// arrays; ``fortran_array`` here is the byte-exact descriptor mirror whose
// ONLY job is to alias a native-Fortran descriptor symbol in a mixed build.
// The two deliberately do NOT share an implementation: ``fortran_array`` is
// a POD whose layout is dictated by the native compiler (no base class /
// virtuals / members allowed), and its index math is stride/lbound-based
// while ``arr`` is contiguous column-major — unifying them would silently
// break descriptor slices.  When adding a new intrinsic/operation, mirror it
// on BOTH sides and add a test on the other side too (audit 3.14/3.14a):
// the two implementations drift loudly on purpose, never silently.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstddef>
#include <cstdlib>
#include <type_traits>
// slice() returns f2c::arr<T,1> views for arithmetic expressions — the
// unified array type must be visible before the descriptor header is used.
#include "array_v2.h"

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

    // ── Whole-array materialization into a contiguous f2c::arr ──
    // Bridge from the descriptor mirror into the unified array type for
    // array EXPRESSIONS (e.g. unary ``-a`` → ``-a.to_arr()``, mirror of
    // f2c::arr's unary operator-, audit 3.14/3.14a).  The result is a
    // 1-based owning arr in column-major element order; iteration goes
    // through the descriptor's own lbound/stride fields so any valid
    // descriptor (incl. one ALLOCATEd by native Fortran) maps to the same
    // element order a contiguous Fortran temporary would have.
    arr<T, Rank> to_arr() const {
        std::array<int, Rank> dims;
        for (int k = 0; k < Rank; ++k) dims[k] = static_cast<int>(_extent(k));
        arr<T, Rank> r(dims);
        T* dst = r.data();
        ptrdiff_t n = 0;
        ptrdiff_t idx[Rank];
        for (int k = 0; k < Rank; ++k) idx[k] = _lbound(k);
        while (true) {
            ptrdiff_t off = 0;
            for (int k = 0; k < Rank; ++k)
                off += (idx[k] - _lbound(k)) * _stride_elems(k);
            dst[n++] = base()[off];
            int k = 0;
            while (k < Rank) {
                idx[k] += 1;
                if (idx[k] <= _lbound(k) + _extent(k) - 1) break;
                idx[k] = _lbound(k);
                ++k;
            }
            if (k >= Rank) break;
        }
        return r;
    }

    // ── Array-section (triplet) slices ─────────────────────────
    // A section of a native-Fortran descriptor (``a(i, :)``) lowers to
    // ``.slice({i, i}, {0, 0})`` — the same range syntax as ``f2c::arr``'s
    // ``slice``.  A deferred-shape array's extents / lower bounds exist only
    // at runtime, so the generated C++ cannot expand ':' to compile-time
    // literals the way ``f2c::arr`` does; instead a 0 bound means "run to
    // the runtime bound" (end==0 → ubound, start==0 → lbound).  A
    // deferred-shape array's legal indices are ≥ lbound (1 by default), so
    // 0 is never a real index.  The returned view is writeable (operator=
    // broadcasts / copies element-wise in column-major order) and usable in
    // arithmetic expressions (returns arr<T,1>).
    template <int R>
    struct slice_view {
        using value_type = T;
        fortran_array* _arr;
        int _start[R], _end[R], _step[R];

        slice_view(fortran_array* arr, const range (&rs)[R]) : _arr(arr) {
            for (int k = 0; k < R; ++k) {
                ptrdiff_t lb = arr->_lbound(k);
                ptrdiff_t ub = lb + arr->_extent(k) - 1;
                _start[k] = rs[k].start == 0 ? (int)lb : rs[k].start;
                _end[k]   = rs[k].end   == 0 ? (int)ub : rs[k].end;
                _step[k]  = rs[k].step;
            }
        }

        ptrdiff_t size() const {
            ptrdiff_t n = 1;
            for (int k = 0; k < R; ++k)
                n *= (_end[k] - _start[k]) / _step[k] + 1;
            return n;
        }

        // Column-major element-wise traversal (innermost dim varies fastest),
        // addressing through the descriptor's own strides so non-contiguous
        // views are covered too.
        template <typename Fn>
        void _each(Fn&& fn) const {
            ptrdiff_t idx[Rank] = {0};
            for (int k = 0; k < R; ++k) idx[k] = _start[k];
            while (true) {
                ptrdiff_t off = 0;
                for (int k = 0; k < R; ++k)
                    off += (idx[k] - _arr->_lbound(k)) * _arr->_stride_elems(k);
                fn(_arr->base() + off);
                int k = 0;
                while (k < R) {
                    idx[k] += _step[k];
                    if (idx[k] <= _end[k]) break;
                    idx[k] = _start[k];
                    ++k;
                }
                if (k >= R) break;
            }
        }

        // Element-wise write-back (column-major; src is a 1-based arr).
        slice_view& operator=(const arr<T, 1>& src) {
            ptrdiff_t n = 1;
            _each([&](T* p) { *p = src(n); ++n; });
            return *this;
        }
        slice_view& operator=(T val) {
            _each([&](T* p) { *p = val; });
            return *this;
        }
        slice_view& operator=(std::initializer_list<T> il) {
            ptrdiff_t n = 0;
            _each([&](T* p) {
                if (n < (ptrdiff_t)il.size()) *p = il.begin()[n];
                ++n;
            });
            return *this;
        }

        // Read as a flat 1-based arr<T,1> (column-major element order).
        arr<T, 1> to_arr() const {
            arr<T, 1> result((int)size());
            ptrdiff_t n = 1;
            _each([&](T* p) { result(n) = *p; ++n; });
            return result;
        }

        friend arr<T, 1> operator+(const slice_view& a, const slice_view& b) {
            return a.to_arr() + b.to_arr();
        }
        friend arr<T, 1> operator-(const slice_view& a, const slice_view& b) {
            return a.to_arr() - b.to_arr();
        }
        friend arr<T, 1> operator*(const slice_view& a, const slice_view& b) {
            return a.to_arr() * b.to_arr();
        }
        friend arr<T, 1> operator/(const slice_view& a, const slice_view& b) {
            return a.to_arr() / b.to_arr();
        }
        template <typename S>
        friend arr<T, 1> operator+(const slice_view& a, S s) {
            return a.to_arr() + static_cast<T>(s);
        }
        template <typename S>
        friend arr<T, 1> operator-(const slice_view& a, S s) {
            return a.to_arr() - static_cast<T>(s);
        }
        template <typename S>
        friend arr<T, 1> operator*(const slice_view& a, S s) {
            return a.to_arr() * static_cast<T>(s);
        }
        template <typename S>
        friend arr<T, 1> operator/(const slice_view& a, S s) {
            return a.to_arr() / static_cast<T>(s);
        }
        template <typename S>
        friend arr<T, 1> operator+(S s, const slice_view& a) {
            return static_cast<T>(s) + a.to_arr();
        }
        template <typename S>
        friend arr<T, 1> operator*(S s, const slice_view& a) {
            return static_cast<T>(s) * a.to_arr();
        }
    };

    slice_view<1> slice(range r0) { return slice_view<1>(this, {r0}); }
    slice_view<2> slice(range r0, range r1) {
        return slice_view<2>(this, {r0, r1});
    }
    slice_view<3> slice(range r0, range r1, range r2) {
        return slice_view<3>(this, {r0, r1, r2});
    }
    slice_view<4> slice(range r0, range r1, range r2, range r3) {
        return slice_view<4>(this, {r0, r1, r2, r3});
    }

    // ── Scalar-dimension slices (rank reduction) ────────────────
    // A scalar (non-range) subscript is a fixed index, not a slice, and
    // expr_hir emits it as a bare index: ``a(k, :)`` → ``.slice(k, {0, 0})``
    // (``{0, 0}`` = runtime full range, as above).  Each overload fixes one
    // dimension and returns a rank-reduced arr in column-major element
    // order — the descriptor mirror of arr's slice(range, int) family in
    // array_v2.h (audit 3.14/3.14a: mirror every operation on BOTH array
    // types).  A fixed row / plane-through-the-first-dims is discontiguous
    // in column-major storage and always copies; a fixed column / plane
    // spanning full stride-1 ranges is a contiguous run of the backing
    // store and returns a non-owning view — exactly like the arr side.
    template <int M = Rank, std::enable_if_t<(M >= 2) && (M <= 2), int> = 0>
    arr<T, 1> slice(ptrdiff_t fixed0, range r1) {
        ptrdiff_t lb0 = _lbound(0), lb1 = _lbound(1);
        ptrdiff_t s1 = r1.start == 0 ? lb1 : r1.start;
        ptrdiff_t e1 = r1.end == 0 ? lb1 + _extent(1) - 1 : r1.end;
        arr<T, 1> result((int)((e1 - s1) / r1.step + 1));
        T* b = base();
        int out = 0;
        for (ptrdiff_t j = s1; j <= e1; j += r1.step)
            result(++out) = b[(fixed0 - lb0) * _stride_elems(0)
                            + (j - lb1) * _stride_elems(1)];
        return result;
    }
    template <int M = Rank, std::enable_if_t<(M >= 2) && (M <= 2), int> = 0>
    arr<T, 1> slice(range r0, ptrdiff_t fixed1) {
        ptrdiff_t lb0 = _lbound(0), lb1 = _lbound(1);
        ptrdiff_t s0 = r0.start == 0 ? lb0 : r0.start;
        ptrdiff_t e0 = r0.end == 0 ? lb0 + _extent(0) - 1 : r0.end;
        int cnt = (int)((e0 - s0) / r0.step + 1);
        T* b = base();
        // A fixed column is a contiguous run of the column-major backing
        // store when the row stride is 1 — return a non-owning view so a
        // write through the section lands in the descriptor's storage
        // (mirror of the arr side, gap_column_slice_out_arg).  Strided or
        // partial columns keep the copy.
        ptrdiff_t first = (s0 - lb0) * _stride_elems(0)
                        + (fixed1 - lb1) * _stride_elems(1);
        ptrdiff_t last = (e0 - lb0) * _stride_elems(0)
                       + (fixed1 - lb1) * _stride_elems(1);
        if (r0.step == 1 && last - first + 1 == cnt)
            return arr<T, 1>(b + first, cnt);
        arr<T, 1> result(cnt);
        int out = 0;
        for (ptrdiff_t i = s0; i <= e0; i += r0.step)
            result(++out) = b[(i - lb0) * _stride_elems(0)
                            + (fixed1 - lb1) * _stride_elems(1)];
        return result;
    }
    template <int M = Rank, std::enable_if_t<(M >= 3) && (M <= 3), int> = 0>
    arr<T, 2> slice(ptrdiff_t fixed0, range r1, range r2) {
        ptrdiff_t lb0 = _lbound(0), lb1 = _lbound(1), lb2 = _lbound(2);
        ptrdiff_t s1 = r1.start == 0 ? lb1 : r1.start;
        ptrdiff_t e1 = r1.end == 0 ? lb1 + _extent(1) - 1 : r1.end;
        ptrdiff_t s2 = r2.start == 0 ? lb2 : r2.start;
        ptrdiff_t e2 = r2.end == 0 ? lb2 + _extent(2) - 1 : r2.end;
        arr<T, 2> result((int)((e1 - s1) / r1.step + 1),
                         (int)((e2 - s2) / r2.step + 1));
        T* b = base();
        int out = 0;
        for (ptrdiff_t k = s2; k <= e2; k += r2.step)
            for (ptrdiff_t j = s1; j <= e1; j += r1.step)
                result(++out) = b[(fixed0 - lb0) * _stride_elems(0)
                                + (j - lb1) * _stride_elems(1)
                                + (k - lb2) * _stride_elems(2)];
        return result;
    }
    template <int M = Rank, std::enable_if_t<(M >= 3) && (M <= 3), int> = 0>
    arr<T, 2> slice(range r0, ptrdiff_t fixed1, range r2) {
        ptrdiff_t lb0 = _lbound(0), lb1 = _lbound(1), lb2 = _lbound(2);
        ptrdiff_t s0 = r0.start == 0 ? lb0 : r0.start;
        ptrdiff_t e0 = r0.end == 0 ? lb0 + _extent(0) - 1 : r0.end;
        ptrdiff_t s2 = r2.start == 0 ? lb2 : r2.start;
        ptrdiff_t e2 = r2.end == 0 ? lb2 + _extent(2) - 1 : r2.end;
        int cnt0 = (int)((e0 - s0) / r0.step + 1);
        int cnt2 = (int)((e2 - s2) / r2.step + 1);
        T* b = base();
        // A full plane through the fixed middle dim is a contiguous run of
        // the column-major backing store when both ranges are stride-1 —
        // non-owning view, mirror of the arr side; otherwise copy.
        ptrdiff_t first = (s0 - lb0) * _stride_elems(0)
                        + (fixed1 - lb1) * _stride_elems(1)
                        + (s2 - lb2) * _stride_elems(2);
        ptrdiff_t last = (e0 - lb0) * _stride_elems(0)
                       + (fixed1 - lb1) * _stride_elems(1)
                       + (e2 - lb2) * _stride_elems(2);
        if (r0.step == 1 && r2.step == 1
                && last - first + 1 == (ptrdiff_t)cnt0 * cnt2)
            return arr<T, 2>(b + first, std::array<int, 2>{cnt0, cnt2});
        arr<T, 2> result(cnt0, cnt2);
        int out = 0;
        for (ptrdiff_t k = s2; k <= e2; k += r2.step)
            for (ptrdiff_t i = s0; i <= e0; i += r0.step)
                result(++out) = b[(i - lb0) * _stride_elems(0)
                                + (fixed1 - lb1) * _stride_elems(1)
                                + (k - lb2) * _stride_elems(2)];
        return result;
    }
    template <int M = Rank, std::enable_if_t<(M >= 3) && (M <= 3), int> = 0>
    arr<T, 2> slice(range r0, range r1, ptrdiff_t fixed2) {
        ptrdiff_t lb0 = _lbound(0), lb1 = _lbound(1), lb2 = _lbound(2);
        ptrdiff_t s0 = r0.start == 0 ? lb0 : r0.start;
        ptrdiff_t e0 = r0.end == 0 ? lb0 + _extent(0) - 1 : r0.end;
        ptrdiff_t s1 = r1.start == 0 ? lb1 : r1.start;
        ptrdiff_t e1 = r1.end == 0 ? lb1 + _extent(1) - 1 : r1.end;
        int cnt0 = (int)((e0 - s0) / r0.step + 1);
        int cnt1 = (int)((e1 - s1) / r1.step + 1);
        T* b = base();
        // A plane at the fixed last dim covers a contiguous run of the
        // column-major backing store when both ranges are stride-1 and span
        // whole dimensions (on a regular descriptor: full dim-0 range, so
        // each of the cnt1 columns is complete) — non-owning view, mirror
        // of the arr side; partial-row or strided planes keep the copy.
        ptrdiff_t first = (s0 - lb0) * _stride_elems(0)
                        + (s1 - lb1) * _stride_elems(1)
                        + (fixed2 - lb2) * _stride_elems(2);
        ptrdiff_t last = (e0 - lb0) * _stride_elems(0)
                       + (e1 - lb1) * _stride_elems(1)
                       + (fixed2 - lb2) * _stride_elems(2);
        if (r0.step == 1 && r1.step == 1
                && last - first + 1 == (ptrdiff_t)cnt0 * cnt1)
            return arr<T, 2>(b + first, std::array<int, 2>{cnt0, cnt1});
        arr<T, 2> result(cnt0, cnt1);
        int out = 0;
        for (ptrdiff_t j = s1; j <= e1; j += r1.step)
            for (ptrdiff_t i = s0; i <= e0; i += r0.step)
                result(++out) = b[(i - lb0) * _stride_elems(0)
                                + (j - lb1) * _stride_elems(1)
                                + (fixed2 - lb2) * _stride_elems(2)];
        return result;
    }

    // ── ALLOCATE / DEALLOCATE on a native-Fortran descriptor ──
    // Generated C++ lowers ``ALLOCATE me(d1, ..., dn)`` (where the defining
    // module stays native Fortran) to ``me.resize(d1, ..., dn)`` and
    // ``DEALLOCATE me`` to ``me.deallocate()``.  The descriptor fields are
    // written to match what the native compiler's own ALLOCATE produces
    // (verified against gfortran 13 / ifx 2021 emitted objects and native
    // ``allocated()`` + element access through the C++-built descriptor):
    //   gfortran : {data; offset; dtype{elem_len,0,rank,type,0}; span;
    //               {stride,1,ubound}[rank]}, dim[0].stride = 1 (column-major)
    //   ifx      : {base_addr; elem_len; 0; flags; rank; type;
    //               {extent,stride_bytes,1}[rank]}
    // Return 0 on success, nonzero on failure — the ``STAT=`` slot of ALLOCATE.

    // Rank-1 descriptor: resize(n).
    int resize(ptrdiff_t n) {
        return _resize_impl(&n, 1);
    }
    // Rank-2 descriptor: resize(d1, d2) (column-major).
    int resize(ptrdiff_t d1, ptrdiff_t d2) {
        ptrdiff_t dims[2] = {d1, d2};
        return _resize_impl(dims, 2);
    }
    // Rank-3 descriptor: resize(d1, d2, d3).
    int resize(ptrdiff_t d1, ptrdiff_t d2, ptrdiff_t d3) {
        ptrdiff_t dims[3] = {d1, d2, d3};
        return _resize_impl(dims, 3);
    }

    // DEALLOCATE me → me.deallocate(): release storage and reset to the
    // unallocated state so native ``allocated()`` reports false.
    void deallocate() {
#ifdef F2C_ABI_IFORT
        if (base_addr) std::free(base_addr);
        base_addr = nullptr;
        _flags = 0x40000080;      // unallocated marker (verified native value)
        for (int k = 0; k < Rank; ++k) { dim[k].extent = 0; dim[k].stride_bytes = 0; dim[k].lower_bound = 0; }
#else
        if (data) std::free(data);
        data = nullptr;
        offset = 0;
        dtype.elem_len = 0; dtype.version = 0; dtype.rank = 0; dtype.type = 0; dtype.attribute = 0;
        span = 0;
        for (int k = 0; k < Rank; ++k) { dim[k].stride = 0; dim[k].lbound = 0; dim[k].ubound = 0; }
#endif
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

private:
    // Element kind → gfortran dtype.type code.  gfortran writes a type code
    // into the descriptor's dtype.type slot on ALLOCATE (integer=1, logical=2,
    // real=3, complex=4, derived=5, character=6 — verified empirically); native
    // code reads it only for type-sensitive runtime checks.  allocated(),
    // size(), element access and deallocate all use data/dims instead (verified
    // with a type=0 descriptor), so an inexact code is benign for those paths.
    // fstring<N> and derived structs are indistinguishable via traits here, so
    // class types keep 0.  ifx does NOT use a type slot: _flags is the
    // allocation marker (0x40000080 unallocated → 0x40000085 allocated,
    // independent of element type) and _type stays 0 — both verified.
    static ptrdiff_t _dtype_type_code() {
        if constexpr (std::is_same<T, bool>::value) return 2;            // logical
        else if constexpr (std::is_integral<T>::value) return 1;         // integer
        else if constexpr (std::is_floating_point<T>::value) return 3;   // real
        else return 0;                                                   // fstring/derived
    }

    // Shared ALLOCATE implementation: allocate Rank-dim column-major storage
    // of extents *dims*, then write every descriptor field exactly as the
    // native compiler's ALLOCATE would.  Returns 0 on success, 1 on failure
    // (the ``STAT=`` slot of ALLOCATE).
    int _resize_impl(const ptrdiff_t* dims, int rank) {
        ptrdiff_t total = 1;
        for (int k = 0; k < rank; ++k) total *= dims[k];
        if (total <= 0) return 1;
        void* mem = std::malloc(static_cast<size_t>(total) * sizeof(T));
        if (!mem) return 1;
#ifdef F2C_ABI_IFORT
        base_addr = mem;
        elem_len = sizeof(T);
        _reserved0 = 0;
        _flags = 0x40000085;              // allocated marker (type-independent)
        _rank = rank;
        _type = 0;                        // ifx leaves this slot unused
        for (int k = 0; k < Rank; ++k) {
            dim[k].extent = (k < rank) ? dims[k] : 0;
            ptrdiff_t stride_elems = 1;
            for (int j = 0; j < k; ++j) stride_elems *= dims[j];
            dim[k].stride_bytes = stride_elems * static_cast<ptrdiff_t>(sizeof(T));
            dim[k].lower_bound = 1;
        }
#else
        data = mem;
        // gfortran convention: data points at the array base, offset is the
        // negative of (total element count - 1).  Native gfortran reads
        // element (i,j) as data[(offset + (i-1)*stride0 + (j-1)*stride1) +
        // 1] - 1 — i.e. the +1/-1 pair cancels and the effective address is
        // data[offset + flat] — so offset MUST be -(total-1) for a native
        // reader to see the same element the C++ side wrote (verified
        // empirically against gfortran 13: ALLOCATE(g(2,2)) sets offset=-3;
        // the descriptor-diff bug showed grid(1,1)=40 instead of 10).
        offset = -static_cast<ptrdiff_t>(total - 1);
        dtype.elem_len = sizeof(T);
        dtype.version = 0;
        dtype.rank = static_cast<signed char>(rank);
        dtype.type = static_cast<signed char>(_dtype_type_code());
        dtype.attribute = 0;
        span = static_cast<ptrdiff_t>(sizeof(T));
        for (int k = 0; k < Rank; ++k) {
            dim[k].stride = (k == 0) ? 1
                : dim[k - 1].stride * ((k - 1 < rank) ? dims[k - 1] : 1);
            dim[k].lbound = 1;
            dim[k].ubound = (k < rank) ? dims[k] : 0;
        }
#endif
        return 0;
    }
};

// ── DOT_PRODUCT over a native-Fortran descriptor slice view ──
// A slice of a deferred-shape array (a(i,:) → slice_view) is a writeable
// view, not an f2c::arr, so the generic f2c::dot_product(const arr<T,N>&, ...)
// overload does not match.  Flatten each view through to_arr() (column-major
// element order — the same order the arr overload iterates) and accumulate
// the element-wise products: identical Fortran semantics.  SFINAE-bound to
// types exposing value_type + to_arr() (i.e. slice_view), so the arr overload
// stays unambiguous.
template <typename SV>
inline typename SV::value_type dot_product(const SV& a, const SV& b) {
    auto av = a.to_arr();
    auto bv = b.to_arr();
    typename SV::value_type s = 0;
    int n = av.capacity() < bv.capacity() ? av.capacity() : bv.capacity();
    for (int i = 0; i < n; ++i) s += av.data()[i] * bv.data()[i];
    return s;
}

// ── ALLOCATED intrinsic for a native-Fortran array descriptor ──
// A descriptor is allocated exactly when its data pointer is non-null — the
// state native ALLOCATE writes and DEALLOCATE resets (see deallocate()).
template<typename T, int Rank>
inline f2c_logical allocated(const fortran_array<T, Rank>& a) {
#ifdef F2C_ABI_IFORT
    return f2c_logical(a.base_addr != nullptr ? -1 : 0);
#else
    return f2c_logical(a.data != nullptr ? -1 : 0);
#endif
}

// ── Unary minus over a native-Fortran array descriptor ──
// ``-a`` (whole-array elementwise negation) materializes a contiguous 1-based
// f2c::arr — the mirror of f2c::arr's unary operator- (audit 3.14/3.14a:
// mirror every operation on BOTH array types).  Passed as an actual argument
// (Fortran ``CALL S(-A)``), f2c_arg's array overload then forwards the
// temporary's data buffer — matching Fortran's actual-argument-temporary
// semantics for an array expression (flang: expression bufferized into a
// temporary before the call).
template<typename T, int Rank, std::enable_if_t<_is_eigen_type_v<T>, int> = 0>
inline arr<T, Rank> operator-(const fortran_array<T, Rank>& a) {
    return -a.to_arr();
}

// gfortran BT_* (basic type) codes from libgfortran's gfortran.h:
// BT_UNKNOWN=0, BT_INTEGER=1, BT_LOGICAL=2, BT_REAL=3, BT_COMPLEX=4,
// BT_CHARACTER=6.  Default to BT_REAL: the aliased integer widths
// (f2c_integer/f2c_i4, f2c_logical_t, ...) share one underlying C++ type per
// configuration so they cannot all be specialized; a deepf2c-generated
// callee only addresses the result buffer through data + dim strides and
// never inspects dtype, and native gfortran callees of the SAME kind
// (REAL result) read the matching code.  complex structs are still
// specialized for correctness.
template <typename T> struct _gfc_bt_code { static const signed char value = 3; };
template <> struct _gfc_bt_code<f2c_complex> { static const signed char value = 4; };
template <> struct _gfc_bt_code<f2c_dcomplex> { static const signed char value = 4; };

// ── Array-valued function result slot (compiler-specific ABI) ─────
// A Fortran array-valued function (explicit-shape RESULT, e.g.
// ``REAL(8) FUNCTION F(X)`` with ``REAL(8) :: F(3,3)``) returns its result
// through a hidden FIRST argument — NOT a scalar return register.  The two
// compilers differ in that argument's shape:
//   gfortran : void f_(gfc_descriptor* result, ...)  — a dope vector
//   ifort    : void f_(T** result, ...)              — address of the data ptr
// ``array_result`` builds the compiler's slot over a caller-owned buffer and
// exposes it as the opaque ABI argument; ``result_data`` recovers the buffer
// on the callee side.  This keeps the generated call site a single expression
// (``f_(f2c::array_result<T,R>(buf, dims, lbounds).abi_arg(), ...)``) while
// the compiler-specific layout lives here in the runtime — mirror of the
// descriptor layouts verified against gfortran 13 / ifx 2021 objects above.
template <typename T, int Rank>
struct array_result {
    array_result(T* data, const std::array<int, Rank>& extents,
                 const std::array<int, Rank>& lower_bounds) {
#ifdef F2C_ABI_IFORT
        _data = data;
#else
        _desc.data = data;
        _desc.offset = 0;
        _desc.dtype.elem_len = sizeof(T);
        _desc.dtype.version = 0;             // GFC_DESCRIPTOR_VERSION
        _desc.dtype.rank = static_cast<signed char>(Rank);
        _desc.dtype.type = _gfc_bt_code<T>::value;  // BT_* code
        _desc.dtype.attribute = 0;
        _desc.span = static_cast<ptrdiff_t>(sizeof(T));
        ptrdiff_t stride = 1;                // column-major
        for (int k = 0; k < Rank; ++k) {
            _desc.dim[k].stride = stride;
            _desc.dim[k].lbound = static_cast<ptrdiff_t>(lower_bounds[k]);
            _desc.dim[k].ubound = static_cast<ptrdiff_t>(
                lower_bounds[k] + extents[k] - 1);
            stride *= static_cast<ptrdiff_t>(extents[k]);
        }
#endif
    }
    void* abi_arg() {
#ifdef F2C_ABI_IFORT
        return static_cast<void*>(&_data);
#else
        return static_cast<void*>(&_desc);
#endif
    }
#ifdef F2C_ABI_IFORT
    T* _data;
#else
    fortran_array<T, Rank> _desc;
#endif
};

// Callee side of an array-valued function: recover the result buffer from the
// hidden FIRST argument (descriptor / data-ptr slot above).
template <typename T, int Rank>
inline T* result_data(void* p) {
#ifdef F2C_ABI_IFORT
    return *static_cast<T**>(p);
#else
    return static_cast<fortran_array<T, Rank>*>(p)->base();
#endif
}

} // namespace f2c
