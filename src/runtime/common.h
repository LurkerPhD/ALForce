// ═══════════════════════════════════════════════════════════════
// alforce runtime — Common definitions
// Include this header in all generated C++ files.
// ═══════════════════════════════════════════════════════════════
#pragma once

// ── Standard headers ──
#include <cstdint>
#include <cstddef>   // for nullptr_t
#include <cstdio>
#include <cstdlib>
#include <cerrno>    // errno macro for C++ standard library compatibility
#include <cmath>
#include <limits>
#include <cstring>
#include <cstdarg>
#include <type_traits>
#include <vector>
#include <algorithm>
// std::function: the C++ representation of a RECURSIVE internal procedure
// (a CONTAINS child that calls itself, directly or through a sibling).
// An `auto` lambda cannot name itself — the reference inside its own body
// would need the type `auto` is deducing — so a recursive child is declared
// as a std::function object instead (see CppLambda.is_recursive).
#include <functional>

// ABI constants.  Included here (not only by the generated file, which
// includes it AFTER this header) because the LOGICAL types below need
// F2C_LOGICAL_TRUE_* at their point of definition.
#include "runtime/abi_mangle.h"

// ── Platform export macros ──
#if defined(_WIN32) || defined(_WIN64)
  #ifdef F2C_EXPORTS
    #define F2C_API __declspec(dllexport)
  #else
    #define F2C_API __declspec(dllimport)
  #endif
#else
  #define F2C_API __attribute__((visibility("default")))
#endif

// ── Character buffer helper (for CHARACTER*(*) function result) ──
// Copies a string to a char buffer with Fortran space-padding semantics
inline void f2c_strcpy(char* dst, size_t dst_len, const char* src, size_t src_len) {
    size_t copy = src_len < dst_len ? src_len : dst_len;
    if (copy) std::memcpy(dst, src, copy);
    for (size_t i = copy; i < dst_len; i++) dst[i] = ' ';
}

// ── Fortran type aliases ──
// ONE type per width, no configuration dependence: the generator resolves a
// bare INTEGER/REAL/LOGICAL/COMPLEX against the source's effective flags and
// emits the width it picked (f2c_i4/f2c_i8, f2c_r4/f2c_r8, f2c_l4/f2c_l8,
// f2c_c8/f2c_c16).  A generated file therefore compiles the same regardless
// of which configuration it is part of, and the runtime no longer needs the
// F2C_INTEGER_IS_I8 / F2C_REAL_IS_DOUBLE macros that used to re-point a
// "default width" name at build time.
//
// Hidden CHARACTER length parameters use a plain f2c_i4: the length is small
// enough that the width only has to agree between a declaration and its
// references in the same generated file.

using f2c_i1      = int8_t;      // INTEGER*1 / BYTE (always 1 byte)
using f2c_i2      = int16_t;     // INTEGER*2
using f2c_i4      = int32_t;     // INTEGER*4 / INTEGER (default kind, -i4)
using f2c_i8      = int64_t;     // INTEGER*8 / INTEGER (-i8)
using f2c_i16     = __int128;    // INTEGER*16 (GNU extension; gfortran-only)

using f2c_r4      = float;       // REAL*4 / REAL (default kind, -r4)
using f2c_r8      = double;      // REAL*8 / REAL (-r8), DOUBLE PRECISION
// DOUBLE PRECISION is 8 bytes in every configuration: ifort -r8 promotes
// only REAL (not DOUBLE PRECISION), and gfortran -r8 builds pair
// -fdefault-real-8 with -fdefault-double-8 (GFORTRAN_DP8 in the test
// infra) so DOUBLE PRECISION stays 8 bytes too — matching the C++ side.
// The historical gfortran -r8 model (DP → 16-byte binary128, f2c_r8 =
// long double) was removed because it had no C++ bit-identical type and
// its 16-byte storage never matched the Fortran side of a mixed build.
using f2c_r16     = long double; // REAL*16 (never affected by -r8)

using f2c_ptr_int = intptr_t;     // Pointer-sized integer (for Cray pointers, LOC())

// ── Type-erased IOMSG variable ──
// The CHARACTER counterpart of ``iostat_var``: an I/O statement's IOMSG=
// target is any default-CHARACTER variable, and the runtime states the
// message through that variable's own characters (F2018 12.11.6: the
// message is blank-padded to the variable's length).  Every CHARACTER
// object at a call site is an fstring<N> (or a view), and binding through
// ``data()``/``capacity()`` is the same contract every CHARACTER form here
// answers, so the width is the target's own.
struct iomsg_var {
    char* ptr = nullptr;
    size_t len = 0;

    bool is_bound() const { return ptr != nullptr; }

    template<typename T>
    void bind(T& v) {
        ptr = v.data();
        len = v.capacity();
    }

    void bind(char* p, size_t n) { ptr = p; len = n; }

    // Place *msg* and blank-fill the rest; a message longer than the
    // variable is truncated, which is what an assignment to a shorter
    // CHARACTER object does.
    void assign(const char* msg) {
        if (!ptr) return;
        size_t i = 0;
        for (; i < len && msg[i]; ++i) ptr[i] = msg[i];
        for (; i < len; ++i) ptr[i] = ' ';
    }
};

// ── Type-erased IOSTAT variable ──
// Accepts both f2c_i4 (default kind) and explicitly-kinded integers
// (e.g., f2c_i4) via template bind(). The IOSTAT value is always small
// enough to truncate safely.
struct iostat_var {
    void* ptr = nullptr;
    size_t elem_size = 0;

    bool is_bound() const { return ptr != nullptr; }

    template<typename T>
    void bind(T& v) {
        ptr = &v;
        elem_size = sizeof(T);
    }

    // The value's type is whatever the CALLER computed in (f2c_i4, f2c_i8,
    // or a plain int); the WIDTH to store through comes from the bound
    // variable's own size.  The 8-byte case is first: f2c_i4 IS int32_t, so
    // testing it before the 64-bit size would shadow an IOSTAT target under
    // -i8 (whose variable is f2c_i8 and whose size is 8) and silently store
    // NOTHING — the target kept its initial value, which read as "IOSTAT
    // always 0" (open_status, write_iostat, read_iostat_* under -i8).
    template<typename V>
    void assign(V val) {
        if (!ptr) return;
        if (elem_size == sizeof(int64_t)) {
            *static_cast<int64_t*>(ptr) = static_cast<int64_t>(val);
        } else if (elem_size == sizeof(int32_t)) {
            *static_cast<int32_t*>(ptr) = static_cast<int32_t>(val);
        } else if (elem_size == sizeof(int16_t)) {
            *static_cast<int16_t*>(ptr) = static_cast<int16_t>(val);
        } else if (elem_size == sizeof(int8_t)) {
            *static_cast<int8_t*>(ptr) = static_cast<int8_t>(val);
        }
    }
};

// LOGICAL: distinct type for template dispatch.  The stored .TRUE. pattern is
// the TARGET COMPILER's (F2C_LOGICAL_TRUE_4 — 1 for gfortran, -1 for ifort),
// not a hardcoded one: the value is observable, since it is what crosses the
// void* ABI and what a LOGICAL→INTEGER assignment yields.  Both compilers
// agree .FALSE. = 0 and agree that truth is "storage is non-zero", so every
// operator below returns the canonical pattern, and equality compares TRUTH
// (not the raw pattern — 1 and -1 are both .TRUE. and must compare equal).
// One type per width, named explicitly, so generated code never depends on
// which configuration compiled it.  gfortran/ifort promote LOGICAL with
// -fdefault-integer-8, so a bare LOGICAL declaration becomes f2c_l8 there and
// f2c_l4 otherwise — the same promotion INTEGER gets.
struct f2c_l4 {
    int32_t val;
    constexpr f2c_l4() : val(0) {}
    // Any integral width keeps its bits: the LOGICAL→INTEGER round trip, and
    // INTEGER→LOGICAL (a widespread extension we mirror).  Templated rather
    // than an int32_t overload so that ANY integral argument is an EXACT match
    // — with a plain int32_t ctor the bool overload below would make `long`,
    // `size_t` and every other width ambiguous (the fix is_integral_v excludes
    // f2c_l4 itself, so the implicit copy ctor is unaffected).
    template<typename I, std::enable_if_t<
                 std::is_integral_v<I> && !std::is_same_v<I, bool>, int> = 0>
    constexpr f2c_l4(I v) : val(static_cast<int32_t>(v)) {}
    // A C++ bool is what every relational and logical expression yields.  It is
    // NOT a LOGICAL value yet — it must become the target's canonical pattern,
    // or `l = (i .LT. n)` would store 1 under ifort (whose .TRUE. is -1), so
    // LOGICAL→INTEGER would read the wrong integer.
    constexpr f2c_l4(bool v) : val(v ? F2C_LOGICAL_TRUE_4 : 0) {}
    constexpr operator int32_t() const { return val; }
    explicit constexpr operator bool() const { return val != 0; }
    template<typename I, std::enable_if_t<
                 std::is_integral_v<I> && !std::is_same_v<I, bool>, int> = 0>
    f2c_l4& operator=(I v) { val = static_cast<int32_t>(v); return *this; }
    f2c_l4& operator=(bool v) { val = v ? F2C_LOGICAL_TRUE_4 : 0; return *this; }
    f2c_l4 operator!() const { return f2c_l4(val ? 0 : F2C_LOGICAL_TRUE_4); }
    friend f2c_l4 operator&&(f2c_l4 a, f2c_l4 b) { return f2c_l4(a.val && b.val ? F2C_LOGICAL_TRUE_4 : 0); }
    friend f2c_l4 operator||(f2c_l4 a, f2c_l4 b) { return f2c_l4(a.val || b.val ? F2C_LOGICAL_TRUE_4 : 0); }
    friend f2c_l4 operator&&(bool a, f2c_l4 b) { return f2c_l4(a && b.val ? F2C_LOGICAL_TRUE_4 : 0); }
    friend f2c_l4 operator||(bool a, f2c_l4 b) { return f2c_l4(a || b.val ? F2C_LOGICAL_TRUE_4 : 0); }
    friend f2c_l4 operator&&(f2c_l4 a, bool b) { return f2c_l4(a.val && b ? F2C_LOGICAL_TRUE_4 : 0); }
    friend f2c_l4 operator||(f2c_l4 a, bool b) { return f2c_l4(a.val || b ? F2C_LOGICAL_TRUE_4 : 0); }
    friend f2c_l4 operator==(f2c_l4 a, f2c_l4 b) { return f2c_l4((a.val != 0) == (b.val != 0) ? F2C_LOGICAL_TRUE_4 : 0); }
    friend f2c_l4 operator!=(f2c_l4 a, f2c_l4 b) { return f2c_l4((a.val != 0) != (b.val != 0) ? F2C_LOGICAL_TRUE_4 : 0); }
    friend f2c_l4 operator==(f2c_l4 a, bool b) { return f2c_l4(static_cast<bool>(a) == b ? F2C_LOGICAL_TRUE_4 : 0); }
    friend f2c_l4 operator!=(f2c_l4 a, bool b) { return f2c_l4(static_cast<bool>(a) != b ? F2C_LOGICAL_TRUE_4 : 0); }
    friend f2c_l4 operator==(bool a, f2c_l4 b) { return f2c_l4(a == static_cast<bool>(b) ? F2C_LOGICAL_TRUE_4 : 0); }
    friend f2c_l4 operator!=(bool a, f2c_l4 b) { return f2c_l4(a != static_cast<bool>(b) ? F2C_LOGICAL_TRUE_4 : 0); }
};

// The global LOGICAL literals emitted into generated code.  Named by WIDTH
// (F2C_TRUE4 / F2C_TRUE8) because a 4-byte LOGICAL and an 8-byte LOGICAL are
// different types on the ABI — passing the 4-byte one where the callee reads
// 8 bytes is the same width bug f2c_arg widening exists to prevent.
inline constexpr f2c_l4 F2C_TRUE4  = F2C_LOGICAL_TRUE_4;
inline constexpr f2c_l4 F2C_FALSE4 = 0;

using f2c_l1      = int8_t;      // LOGICAL*1
using f2c_l2      = int16_t;     // LOGICAL*2

// LOGICAL*8: distinct type (like f2c_l4) so list-directed output
// prints T/F.  gfortran and ifort both support LOGICAL*8 (8-byte logical).
// Same canonical-pattern and compare-truth rules as f2c_l4 above.
struct f2c_l8 {
    int64_t val;
    constexpr f2c_l8() : val(0) {}
    // See f2c_l4: templated so every integral width is an exact match.
    template<typename I, std::enable_if_t<
                 std::is_integral_v<I> && !std::is_same_v<I, bool>, int> = 0>
    constexpr f2c_l8(I v) : val(static_cast<int64_t>(v)) {}
    // A C++ bool must become the target's canonical pattern (see f2c_l4).
    constexpr f2c_l8(bool v) : val(v ? F2C_LOGICAL_TRUE_8 : 0) {}
    constexpr operator int64_t() const { return val; }
    explicit constexpr operator bool() const { return val != 0; }
    template<typename I, std::enable_if_t<
                 std::is_integral_v<I> && !std::is_same_v<I, bool>, int> = 0>
    f2c_l8& operator=(I v) { val = static_cast<int64_t>(v); return *this; }
    f2c_l8& operator=(bool v) { val = v ? F2C_LOGICAL_TRUE_8 : 0; return *this; }
    f2c_l8 operator!() const { return f2c_l8(val ? 0 : F2C_LOGICAL_TRUE_8); }
    friend f2c_l8 operator&&(f2c_l8 a, f2c_l8 b) { return f2c_l8(a.val && b.val ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator||(f2c_l8 a, f2c_l8 b) { return f2c_l8(a.val || b.val ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator&&(bool a, f2c_l8 b) { return f2c_l8(a && b.val ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator||(bool a, f2c_l8 b) { return f2c_l8(a || b.val ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator&&(f2c_l8 a, bool b) { return f2c_l8(a.val && b ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator||(f2c_l8 a, bool b) { return f2c_l8(a.val || b ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator==(f2c_l8 a, f2c_l8 b) { return f2c_l8((a.val != 0) == (b.val != 0) ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator!=(f2c_l8 a, f2c_l8 b) { return f2c_l8((a.val != 0) != (b.val != 0) ? F2C_LOGICAL_TRUE_8 : 0); }
    // Comparison against a C++ ``bool`` — the shape EVERY relational and
    // logical expression has — must compare TRUTH, not the raw pattern.
    // ``bool`` materializes to F2C_LOGICAL_TRUE_8 (-1 on ifort), while
    // ``static_cast<int64_t>(true)`` is 1, so the old ``a.val ==
    // static_cast<int64_t>(b)`` called two equal .TRUE. values unequal:
    // measured ``(x && y) == true`` → 0 under the ifort ABI while both
    // operands held -1 (tests/e2e_single/logical_true_pattern_is_canonical.f,
    // i8_ifort).  f2c_l4 already compared through ``static_cast<bool>`` (the
    // same fix, #7); l8 kept the raw comparison.
    friend f2c_l8 operator==(f2c_l8 a, bool b) { return f2c_l8(static_cast<bool>(a) == b ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator!=(f2c_l8 a, bool b) { return f2c_l8(static_cast<bool>(a) != b ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator==(bool a, f2c_l8 b) { return f2c_l8(a == static_cast<bool>(b) ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator!=(bool a, f2c_l8 b) { return f2c_l8(a != static_cast<bool>(b) ? F2C_LOGICAL_TRUE_8 : 0); }
    // Mixed LOGICAL*8 / LOGICAL*4.  Without these exact matches, `l8 || l4`
    // is AMBIGUOUS: the built-in `operator||(bool, bool)` is viable (|| takes
    // a CONTEXTUAL conversion to bool, which does consider the explicit
    // `operator bool` both types declare) and so are `operator||(f2c_l8,bool)`
    // and `operator||(bool,f2c_l4)` — no single candidate is better, so g++
    // rejects it (zblat3_64.cpp:1300, only in the ILP64 variants, which is
    // where the two logical widths meet).  An exact match beats all of them.
    // The result is the WIDER type so a chained `a || b || c` stays in l8.
    friend f2c_l8 operator&&(f2c_l8 a, f2c_l4 b) { return f2c_l8(a.val && b.val ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator||(f2c_l8 a, f2c_l4 b) { return f2c_l8(a.val || b.val ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator&&(f2c_l4 a, f2c_l8 b) { return f2c_l8(a.val && b.val ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator||(f2c_l4 a, f2c_l8 b) { return f2c_l8(a.val || b.val ? F2C_LOGICAL_TRUE_8 : 0); }
    // The RELATIONAL pair has the same ambiguity and had no exact match, so
    // ``l8 != l4`` was rejected outright.  It reaches generated code through
    // the intrinsics whose result is DEFAULT logical while their operand's
    // kind is LOGICAL*8 (``ASSOCIATED`` and ALLOCATED return ``f2c_l4`` —
    // their own declared result — and a LOGICAL*8 variable compares against
    // it), which is exactly a ``l8 OP l4`` pair (measured:
    // gap_dg_proc_ptr_36 under -i8).
    friend f2c_l8 operator==(f2c_l8 a, f2c_l4 b) { return f2c_l8((a.val != 0) == (b.val != 0) ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator!=(f2c_l8 a, f2c_l4 b) { return f2c_l8((a.val != 0) != (b.val != 0) ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator==(f2c_l4 a, f2c_l8 b) { return f2c_l8((a.val != 0) == (b.val != 0) ? F2C_LOGICAL_TRUE_8 : 0); }
    friend f2c_l8 operator!=(f2c_l4 a, f2c_l8 b) { return f2c_l8((a.val != 0) != (b.val != 0) ? F2C_LOGICAL_TRUE_8 : 0); }
};

inline constexpr f2c_l8 F2C_TRUE8  = F2C_LOGICAL_TRUE_8;
inline constexpr f2c_l8 F2C_FALSE8 = 0;

// LOGICAL widths that are DISTINCT types (f2c_l1/f2c_l2 are plain int8_t/
// int16_t).  A read of one of these cannot ride the integral path: f2c_l4 and
// f2c_l8 are class types, so `std::is_integral_v<T>` is false and the L edit
// descriptor silently consumed nothing — `READ(NIN,FMT=9984)SNAMET,LTESTT`
// with 9984 = (A10,L2) left LTESTT at .FALSE., and all 17 BLAS Level-2
// routines printed "WAS NOT TESTED".
template<typename T> struct is_f2c_logical : std::false_type {};
template<> struct is_f2c_logical<f2c_l4> : std::true_type {};
template<> struct is_f2c_logical<f2c_l8> : std::true_type {};

using f2c_l16     = __int128;    // LOGICAL*16 (GNU extension; gfortran-only)

struct f2c_c32;

// ── Complex types (Fortran memory layout) ──
struct f2c_c8;
struct f2c_c16 {
    f2c_r8 r, i;   // Always 8 bytes per component (COMPLEX*16 = 16 bytes total)
    f2c_c16() : r(0), i(0) {}
    f2c_c16(int v) : r(static_cast<f2c_r8>(v)), i(0) {}
    f2c_c16(f2c_r4 v) : r(static_cast<f2c_r8>(v)), i(0) {}
    f2c_c16(f2c_r8 vr, f2c_r8 vi = 0) : r(vr), i(vi) {}
    // Any integer width other than `int` — same statement the assignment
    // operator below makes, and for the same reason: `long` reaches
    // `f2c_c16(int)` and `f2c_c16(f2c_r8)` through equally ranked
    // conversions, so `f2c_c16(long)` is AMBIGUOUS.  Measured: an array
    // cross-type copy of an `-i8` INTEGER into a COMPLEX*16 array
    // (array_v2.h's `static_cast<T>(src[i])`, gap_dg_reshape-complex).
    template<typename I, typename = std::enable_if_t<std::is_integral<I>::value>>
    f2c_c16(I v) : r(static_cast<f2c_r8>(v)), i(0) {}
    f2c_c16(const f2c_c8& o);
    f2c_c16& operator=(f2c_r8 v) { r = v; i = 0; return *this; }
    f2c_c16& operator=(int v) { r = static_cast<f2c_r8>(v); i = 0; return *this; }
    // Any other integer width (f2c_i8/long on an ILP64 build, char, ...).
    // Without this, `z = i8` is AMBIGUOUS: `operator=(f2c_r8)` and
    // `operator=(int)` each need one conversion from `long` and the two are
    // equally ranked (zblat3_64.cpp:5281 — `‘f2c_c16’ and ‘f2c_i8’`).  The
    // template deduces the exact type, so its conversion sequence is the
    // identity — strictly better than either non-template candidate.
    // Integral only: a REAL*16 (f2c_r16) assignment must keep going through
    // the f2c_r8 overload, not silently truncate through this one.
    template<typename I,
             typename = std::enable_if_t<std::is_integral<I>::value>>
    f2c_c16& operator=(I v) {
        r = static_cast<f2c_r8>(v); i = 0; return *this;
    }
    f2c_c16& operator=(const f2c_c8& o);
    // Fortran COMPLEX-to-REAL assignment: take real part
    operator f2c_r8() const { return r; }
};
struct f2c_c8  {
    f2c_r4 r, i;   // Always 4-byte float per component (COMPLEX*8 = 8 bytes total)
    f2c_c8() : r(0), i(0) {}
    f2c_c8(int v) : r(static_cast<f2c_r4>(v)), i(0) {}
    f2c_c8(f2c_r4 vr, f2c_r4 vi = 0) : r(vr), i(vi) {}
    // Any integer width other than `int` — see the note on f2c_c16's
    // templated constructor: `long` is equally convertible to `int` and to
    // `f2c_r4`, so `f2c_c8(long)` is AMBIGUOUS without this.
    template<typename I, typename = std::enable_if_t<std::is_integral<I>::value>>
    f2c_c8(I v) : r(static_cast<f2c_r4>(v)), i(0) {}
    f2c_c8& operator=(f2c_r4 v) { r = v; i = 0; return *this; }
    f2c_c8& operator=(f2c_r8 v) { r = static_cast<f2c_r4>(v); i = 0; return *this; }
    f2c_c8& operator=(int v) { r = static_cast<f2c_r4>(v); i = 0; return *this; }
    // Any other integer width — see the note on f2c_c16's template.  Here it
    // is not a corner case: ALL THREE non-template overloads above are
    // conversions from any integer other than `int`, so `z8 = i8` has no
    // unique best candidate at all.
    template<typename I,
             typename = std::enable_if_t<std::is_integral<I>::value>>
    f2c_c8& operator=(I v) {
        r = static_cast<f2c_r4>(v); i = 0; return *this;
    }
    // Fortran COMPLEX-to-REAL assignment: take real part
    operator f2c_r4() const { return r; }
    // Allow implicit conversion from f2c_c16 (narrowing double → float for COMPLEX*8)
    f2c_c8& operator=(const f2c_c16& o) {
        r = static_cast<f2c_r4>(o.r);
        i = static_cast<f2c_r4>(o.i);
        return *this;
    }
};

// COMPLEX*32 (32 bytes total) — must be defined after f2c_c8 and f2c_c16
struct f2c_c32 {
    f2c_r16 r, i;
    f2c_c32() : r(0), i(0) {}
    f2c_c32(int v) : r(static_cast<f2c_r16>(v)), i(0) {}
    f2c_c32& operator=(const f2c_c8& o) {
        r = static_cast<f2c_r16>(o.r);
        i = static_cast<f2c_r16>(o.i);
        return *this;
    }
    f2c_c32& operator=(const f2c_c16& o) {
        r = static_cast<f2c_r16>(o.r);
        i = static_cast<f2c_r16>(o.i);
        return *this;
    }
    size_t size() const { return sizeof(*this); }
    const void* data() const { return this; }
    void* data() { return this; }
};

// ── Overflow-safe complex division (Smith's algorithm) ──
//
// The textbook formula
//
//     (a.r*b.r + a.i*b.i) / d,   d = b.r*b.r + b.i*b.i
//
// overflows in the *intermediate* products even when the quotient itself is
// perfectly representable: (5.2E291 - 4.6E291i) / (1.74E146 - 0i) needs
// a.r*b.r = 9.1E437, far past DBL_MAX = 1.8E308, while the answer is only
// 3.0E145.  gfortran compiles COMPLEX/COMPLEX with the scaled form instead,
// so the same source yields a finite result there.  The damage showed up as
// ZTRSM writing Inf, ZHERK turning it into -Inf, and ZPOTRF2's `AJJ.LE.ZERO`
// then reporting a positive definite matrix as indefinite (zcposv.f type 9,
// ANORM = 1/SMALL ≈ 4.0E292 — the only matrix type large enough to reach it).
//
// Smith: divide numerator and denominator by t = max(|b.r|,|b.i|).  Every
// product is then bounded by the quotient's own magnitude.  A zero
// denominator still yields NaN/inf, exactly as the textbook form does.
inline void f2c_complex_div_parts(double ar, double ai, double br, double bi,
                                  double& qr, double& qi) {
    if (std::fabs(br) >= std::fabs(bi)) {
        double t = bi / br;
        double d = br + bi * t;
        qr = (ar + ai * t) / d;
        qi = (ai - ar * t) / d;
    } else {
        double t = br / bi;
        double d = bi + br * t;
        qr = (ar * t + ai) / d;
        qi = (ai * t - ar) / d;
    }
}

// f2c_c8 arithmetic with scalars (components are always f2c_r4 = float)
inline f2c_c8 operator+(f2c_c8 a, f2c_c8 b) { return {a.r + b.r, a.i + b.i}; }
inline f2c_c8 operator-(f2c_c8 a, f2c_c8 b) { return {a.r - b.r, a.i - b.i}; }
inline f2c_c8 operator+(f2c_c8 a) { return a; }
inline f2c_c8 operator-(f2c_c8 a) { return {-a.r, -a.i}; }
inline f2c_c8 operator*(f2c_c8 a, f2c_c8 b) { return {a.r*b.r - a.i*b.i, a.r*b.i + a.i*b.r}; }
inline f2c_c8 operator/(f2c_c8 a, f2c_c8 b) {
    double qr, qi;
    f2c_complex_div_parts(a.r, a.i, b.r, b.i, qr, qi);
    return {static_cast<f2c_r4>(qr), static_cast<f2c_r4>(qi)};
}
inline f2c_c8 operator+(f2c_c8 a, f2c_r4 s) { return {a.r + static_cast<f2c_r4>(s), a.i}; }
inline f2c_c8 operator-(f2c_c8 a, f2c_r4 s) { return {a.r - static_cast<f2c_r4>(s), a.i}; }
inline f2c_c8 operator*(f2c_c8 a, f2c_r4 s) { return {a.r * static_cast<f2c_r4>(s), a.i * static_cast<f2c_r4>(s)}; }
inline f2c_c8 operator/(f2c_c8 a, f2c_r4 s) { return {a.r / static_cast<f2c_r4>(s), a.i / static_cast<f2c_r4>(s)}; }
inline f2c_c8 operator+(f2c_r4 s, f2c_c8 a) { return {static_cast<f2c_r4>(s) + a.r, a.i}; }
inline f2c_c8 operator-(f2c_r4 s, f2c_c8 a) { return {static_cast<f2c_r4>(s) - a.r, -a.i}; }
inline f2c_c8 operator*(f2c_r4 s, f2c_c8 a) { return {static_cast<f2c_r4>(s) * a.r, static_cast<f2c_r4>(s) * a.i}; }
inline f2c_c8 operator/(f2c_r4 s, f2c_c8 a) {
    // s / (zr,zi) = (s,0) / (zr,zi) = complex division, NOT element-wise
    double qr, qi;
    f2c_complex_div_parts(static_cast<double>(s), 0.0, a.r, a.i, qr, qi);
    return {static_cast<f2c_r4>(qr), static_cast<f2c_r4>(qi)};
}
// f2c_c8 with integer scalars
inline f2c_c8 operator+(f2c_c8 a, int s) { return {a.r + static_cast<f2c_r4>(s), a.i}; }
inline f2c_c8 operator-(f2c_c8 a, int s) { return {a.r - static_cast<f2c_r4>(s), a.i}; }
inline f2c_c8 operator*(f2c_c8 a, int s) { return {a.r * static_cast<f2c_r4>(s), a.i * static_cast<f2c_r4>(s)}; }
inline f2c_c8 operator/(f2c_c8 a, int s) { return {a.r / static_cast<f2c_r4>(s), a.i / static_cast<f2c_r4>(s)}; }
inline f2c_c8 operator+(int s, f2c_c8 a) { return {static_cast<f2c_r4>(s) + a.r, a.i}; }
inline f2c_c8 operator-(int s, f2c_c8 a) { return {static_cast<f2c_r4>(s) - a.r, -a.i}; }
inline f2c_c8 operator*(int s, f2c_c8 a) { return {static_cast<f2c_r4>(s) * a.r, static_cast<f2c_r4>(s) * a.i}; }
inline f2c_c8 operator/(int s, f2c_c8 a) {
    // s / (zr,zi) = (s,0) / (zr,zi) = complex division, NOT element-wise
    double qr, qi;
    f2c_complex_div_parts(static_cast<double>(s), 0.0, a.r, a.i, qr, qi);
    return {static_cast<f2c_r4>(qr), static_cast<f2c_r4>(qi)};
}

inline f2c_c16 operator+(int s, f2c_c16 a) { return {static_cast<f2c_r8>(s) + a.r, a.i}; }
inline f2c_c16 operator-(int s, f2c_c16 a) { return {static_cast<f2c_r8>(s) - a.r, -a.i}; }
inline f2c_c16 operator*(int s, f2c_c16 a) { return {static_cast<f2c_r8>(s) * a.r, static_cast<f2c_r8>(s) * a.i}; }
inline f2c_c16 operator/(int s, f2c_c16 a) {
    double qr, qi;
    f2c_complex_div_parts(static_cast<double>(s), 0.0, a.r, a.i, qr, qi);
    return {qr, qi};
}
// f2c_c8 comparison operators
inline f2c_l4 operator==(f2c_c8 a, f2c_c8 b) { return f2c_l4(a.r == b.r && a.i == b.i ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_c8 a, f2c_c8 b) { return f2c_l4(a.r != b.r || a.i != b.i ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator==(f2c_c16 a, f2c_c16 b) { return f2c_l4(a.r == b.r && a.i == b.i ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_c16 a, f2c_c16 b) { return f2c_l4(a.r != b.r || a.i != b.i ? F2C_LOGICAL_TRUE_4 : 0); }
// f2c_c8 comparison with scalar (Fortran: imaginary part treated as zero)
inline f2c_l4 operator==(f2c_c8 a, f2c_r4 s) { return f2c_l4(a.r == static_cast<f2c_r4>(s) && a.i == f2c_r4{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_c8 a, f2c_r4 s) { return f2c_l4(a.r != static_cast<f2c_r4>(s) || a.i != f2c_r4{0} ? F2C_LOGICAL_TRUE_4 : 0); }
// double → f2c_r4 (=float) and double → int are equally valid conversions,
// making operator==(f2c_c8, double) ambiguous without this overload.
inline f2c_l4 operator==(f2c_c8 a, double s) { return f2c_l4(a.r == static_cast<f2c_r4>(s) && a.i == f2c_r4{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_c8 a, double s) { return f2c_l4(a.r != static_cast<f2c_r4>(s) || a.i != f2c_r4{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator==(f2c_c16 a, f2c_r8 s) { return f2c_l4(a.r == s && a.i == f2c_r8{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_c16 a, f2c_r8 s) { return f2c_l4(a.r != s || a.i != f2c_r8{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator==(f2c_c8 a, int s) { return f2c_l4(a.r == static_cast<f2c_r4>(s) && a.i == f2c_r4{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_c8 a, int s) { return f2c_l4(a.r != static_cast<f2c_r4>(s) || a.i != f2c_r4{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator==(f2c_c16 a, int s) { return f2c_l4(a.r == static_cast<f2c_r8>(s) && a.i == f2c_r8{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_c16 a, int s) { return f2c_l4(a.r != static_cast<f2c_r8>(s) || a.i != f2c_r8{0} ? F2C_LOGICAL_TRUE_4 : 0); }
// Mixed f2c_c16 ↔ f2c_c8 comparisons
inline f2c_l4 operator==(f2c_c16 a, f2c_c8 b) { return f2c_l4(a.r == static_cast<f2c_r8>(b.r) && a.i == static_cast<f2c_r8>(b.i) ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_c16 a, f2c_c8 b) { return f2c_l4(a.r != static_cast<f2c_r8>(b.r) || a.i != static_cast<f2c_r8>(b.i) ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator==(f2c_c8 a, f2c_c16 b) { return f2c_l4(static_cast<f2c_r8>(a.r) == b.r && static_cast<f2c_r8>(a.i) == b.i ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_c8 a, f2c_c16 b) { return f2c_l4(static_cast<f2c_r8>(a.r) != b.r || static_cast<f2c_r8>(a.i) != b.i ? F2C_LOGICAL_TRUE_4 : 0); }

// Scalar on the LEFT, complex on the RIGHT: the exact mirror of the
// complex-left family above.  Fortran's numeric promotion (F2018
// 10.1.5.2.2) makes REAL/INTEGER vs COMPLEX a legal comparison with the
// scalar promoted to a COMPLEX of zero imaginary part, and the source
// order is preserved in the emitted C++, so both orders must exist.  The
// arithmetic operators already carry this mirror
// (``operator+(f2c_r8 s, f2c_c8 a)`` et al. below); the comparisons did
// not, so ``TST.EQ.ZERO`` (TST REAL, ZERO COMPLEX) lowered to
// ``f2c_r4 == f2c_c8`` was ambiguous between the built-in
// ``(float, float)`` and ``(c8, c8)`` (float converts to f2c_c8) —
// neither candidate is better, hence "ambiguous overload"
// (SRC/clahqr.cpp:145).  Three scalar types × two complex widths, both
// relations: the six pairs the ordered-matrix probe found missing.
//
// ``f2c_r4``/``f2c_r8``/``f2c_i4`` are typedefs for float/double/int
// (common.h:61-66), so one spelling each covers the whole scalar family.
inline f2c_l4 operator==(f2c_r4 s, f2c_c8 a) { return f2c_l4(a.r == static_cast<f2c_r4>(s) && a.i == f2c_r4{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_r4 s, f2c_c8 a) { return f2c_l4(a.r != static_cast<f2c_r4>(s) || a.i != f2c_r4{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator==(f2c_r8 s, f2c_c8 a) { return f2c_l4(a.r == static_cast<f2c_r4>(s) && a.i == f2c_r4{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_r8 s, f2c_c8 a) { return f2c_l4(a.r != static_cast<f2c_r4>(s) || a.i != f2c_r4{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator==(f2c_i4 s, f2c_c8 a) { return f2c_l4(a.r == static_cast<f2c_r4>(s) && a.i == f2c_r4{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_i4 s, f2c_c8 a) { return f2c_l4(a.r != static_cast<f2c_r4>(s) || a.i != f2c_r4{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator==(f2c_r4 s, f2c_c16 a) { return f2c_l4(a.r == static_cast<f2c_r8>(s) && a.i == f2c_r8{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_r4 s, f2c_c16 a) { return f2c_l4(a.r != static_cast<f2c_r8>(s) || a.i != f2c_r8{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator==(f2c_r8 s, f2c_c16 a) { return f2c_l4(a.r == s && a.i == f2c_r8{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_r8 s, f2c_c16 a) { return f2c_l4(a.r != s || a.i != f2c_r8{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator==(f2c_i4 s, f2c_c16 a) { return f2c_l4(a.r == static_cast<f2c_r8>(s) && a.i == f2c_r8{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_i4 s, f2c_c16 a) { return f2c_l4(a.r != static_cast<f2c_r8>(s) || a.i != f2c_r8{0} ? F2C_LOGICAL_TRUE_4 : 0); }

// f2c_c8 with f2c_r8: f2c_r4 (float) and f2c_r8 (double) are always distinct
// types, so the f2c_r4 overloads above never cover an f2c_r8 operand.
inline f2c_c8 operator+(f2c_c8 a, f2c_r8 s) { return {a.r + static_cast<f2c_r4>(s), a.i}; }
inline f2c_c8 operator-(f2c_c8 a, f2c_r8 s) { return {a.r - static_cast<f2c_r4>(s), a.i}; }
inline f2c_c8 operator*(f2c_c8 a, f2c_r8 s) { return {a.r * static_cast<f2c_r4>(s), a.i * static_cast<f2c_r4>(s)}; }
inline f2c_c8 operator/(f2c_c8 a, f2c_r8 s) { return {a.r / static_cast<f2c_r4>(s), a.i / static_cast<f2c_r4>(s)}; }
inline f2c_c8 operator+(f2c_r8 s, f2c_c8 a) { return {static_cast<f2c_r4>(s + a.r), static_cast<f2c_r4>(a.i)}; }
inline f2c_c8 operator-(f2c_r8 s, f2c_c8 a) { return {static_cast<f2c_r4>(s - a.r), static_cast<f2c_r4>(-a.i)}; }
inline f2c_c8 operator*(f2c_r8 s, f2c_c8 a) { return {static_cast<f2c_r4>(s * a.r), static_cast<f2c_r4>(s * a.i)}; }
inline f2c_c8 operator/(f2c_r8 s, f2c_c8 a) {
    double qr, qi;
    f2c_complex_div_parts(s, 0.0, a.r, a.i, qr, qi);
    return {static_cast<f2c_r4>(qr), static_cast<f2c_r4>(qi)};
}

// f2c_c16 conversion from f2c_c8 (defined after f2c_c8 is complete)
inline f2c_c16::f2c_c16(const f2c_c8& o) : r(static_cast<f2c_r8>(o.r)), i(static_cast<f2c_r8>(o.i)) {}
inline f2c_c16& f2c_c16::operator=(const f2c_c8& o) { r = static_cast<f2c_r8>(o.r); i = static_cast<f2c_r8>(o.i); return *this; }
inline f2c_c16 to_dcomplex(const f2c_c8& o) { return {static_cast<f2c_r8>(o.r), static_cast<f2c_r8>(o.i)}; }

// f2c_c8 compound assignment — the same four operators as the f2c_c16 block
// below, for the same reason: the reduction kernels (``sum`` / ``product`` /
// ``dot_product``) accumulate with ``+=``, so a COMPLEX(4) array had no
// candidate at all and the SUM of one failed to compile (measured:
// gap_dg_equiv_7's ``sum(abs(a - ...))``).
inline f2c_c8& operator+=(f2c_c8& a, f2c_c8 b) { a.r += b.r; a.i += b.i; return a; }
inline f2c_c8& operator-=(f2c_c8& a, f2c_c8 b) { a.r -= b.r; a.i -= b.i; return a; }
inline f2c_c8& operator*=(f2c_c8& a, f2c_c8 b) {
    const f2c_r4 tr = a.r * b.r - a.i * b.i;
    a.i = a.r * b.i + a.i * b.r;
    a.r = tr;
    return a;
}
inline f2c_c8& operator/=(f2c_c8& a, f2c_c8 b) {
    const f2c_r4 d = b.r * b.r + b.i * b.i;
    const f2c_r4 tr = (a.r * b.r + a.i * b.i) / d;
    a.i = (a.i * b.r - a.r * b.i) / d;
    a.r = tr;
    return a;
}

// f2c_c16 compound assignment (needed by the matmul kernels)
inline f2c_c16& operator+=(f2c_c16& a, f2c_c16 b) { a.r += b.r; a.i += b.i; return a; }inline f2c_c16& operator-=(f2c_c16& a, f2c_c16 b) { a.r -= b.r; a.i -= b.i; return a; }
inline f2c_c16& operator*=(f2c_c16& a, f2c_c16 b) { f2c_r8 tr = a.r*b.r - a.i*b.i; a.i = a.r*b.i + a.i*b.r; a.r = tr; return a; }
inline f2c_c16& operator/=(f2c_c16& a, f2c_c16 b) {
    double qr, qi;
    f2c_complex_div_parts(a.r, a.i, b.r, b.i, qr, qi);
    a.r = qr;
    a.i = qi;
    return a;
}

// f2c_c16 arithmetic with scalars
inline f2c_c16 operator+(f2c_c16 a, f2c_c16 b) { return {a.r + b.r, a.i + b.i}; }
inline f2c_c16 operator-(f2c_c16 a, f2c_c16 b) { return {a.r - b.r, a.i - b.i}; }
inline f2c_c16 operator+(f2c_c16 a) { return a; }
inline f2c_c16 operator-(f2c_c16 a) { return {-a.r, -a.i}; }
inline f2c_c16 operator*(f2c_c16 a, f2c_c16 b) { return {a.r*b.r - a.i*b.i, a.r*b.i + a.i*b.r}; }
inline f2c_c16 operator/(f2c_c16 a, f2c_c16 b) {
    double qr, qi;
    f2c_complex_div_parts(a.r, a.i, b.r, b.i, qr, qi);
    return {qr, qi};
}
inline f2c_c16 operator+(f2c_c16 a, f2c_r8 s) { return {a.r + s, a.i}; }
inline f2c_c16 operator-(f2c_c16 a, f2c_r8 s) { return {a.r - s, a.i}; }
inline f2c_c16 operator*(f2c_c16 a, f2c_r8 s) { return {a.r * s, a.i * s}; }
inline f2c_c16 operator/(f2c_c16 a, f2c_r8 s) { return {a.r / s, a.i / s}; }
inline f2c_c16 operator+(f2c_r8 s, f2c_c16 a) { return {s + a.r, a.i}; }
inline f2c_c16 operator-(f2c_r8 s, f2c_c16 a) { return {s - a.r, -a.i}; }
inline f2c_c16 operator*(f2c_r8 s, f2c_c16 a) { return {s * a.r, s * a.i}; }
inline f2c_c16 operator/(f2c_r8 s, f2c_c16 a) {
    double qr, qi;
    f2c_complex_div_parts(s, 0.0, a.r, a.i, qr, qi);
    return {qr, qi};
}
inline f2c_c16 operator+(f2c_c16 a, int s) { return {a.r + static_cast<f2c_r8>(s), a.i}; }
inline f2c_c16 operator-(f2c_c16 a, int s) { return {a.r - static_cast<f2c_r8>(s), a.i}; }
inline f2c_c16 operator*(f2c_c16 a, int s) { return {a.r * static_cast<f2c_r8>(s), a.i * static_cast<f2c_r8>(s)}; }
inline f2c_c16 operator/(f2c_c16 a, int s) { return {a.r / static_cast<f2c_r8>(s), a.i / static_cast<f2c_r8>(s)}; }

// Mixed f2c_c16 ↔ f2c_c8 arithmetic: promote f2c_c8 to f2c_c16
inline f2c_c16 operator+(f2c_c16 a, f2c_c8 b) { return {a.r + static_cast<f2c_r8>(b.r), a.i + static_cast<f2c_r8>(b.i)}; }
inline f2c_c16 operator-(f2c_c16 a, f2c_c8 b) { return {a.r - static_cast<f2c_r8>(b.r), a.i - static_cast<f2c_r8>(b.i)}; }
inline f2c_c16 operator*(f2c_c16 a, f2c_c8 b) { return {a.r*static_cast<f2c_r8>(b.r) - a.i*static_cast<f2c_r8>(b.i), a.r*static_cast<f2c_r8>(b.i) + a.i*static_cast<f2c_r8>(b.r)}; }
inline f2c_c16 operator/(f2c_c16 a, f2c_c8 b) {
    double qr, qi;
    f2c_complex_div_parts(a.r, a.i, static_cast<f2c_r8>(b.r),
                          static_cast<f2c_r8>(b.i), qr, qi);
    return {qr, qi};
}
inline f2c_c16 operator+(f2c_c8 a, f2c_c16 b) { return {static_cast<f2c_r8>(a.r) + b.r, static_cast<f2c_r8>(a.i) + b.i}; }
inline f2c_c16 operator-(f2c_c8 a, f2c_c16 b) { return {static_cast<f2c_r8>(a.r) - b.r, static_cast<f2c_r8>(a.i) - b.i}; }
inline f2c_c16 operator*(f2c_c8 a, f2c_c16 b) { return {static_cast<f2c_r8>(a.r)*b.r - static_cast<f2c_r8>(a.i)*b.i, static_cast<f2c_r8>(a.r)*b.i + static_cast<f2c_r8>(a.i)*b.r}; }
inline f2c_c16 operator/(f2c_c8 a, f2c_c16 b) {
    double qr, qi;
    f2c_complex_div_parts(static_cast<f2c_r8>(a.r), static_cast<f2c_r8>(a.i),
                          b.r, b.i, qr, qi);
    return {qr, qi};
}

// f2c_c16 with C++ double — f2c_r8 is always `double`, so these would
// always duplicate the f2c_r8 overloads above. Removed to avoid redefinition.

// ── Intrinsic function wrappers ──

// ── PRESENT intrinsic (optional argument check) ──
// In gfortran ABI, absent optional args are passed as null pointers.
inline bool present_(const void* p) { return p != nullptr; }

// ── Implied-DO construct ──
#include "f2c_implied_do.h"

// ── DATA initialization helper ──
#include "f2c_data.h"

// Trait: the type IS an ABI descriptor — an object whose WHOLE VALUE is what
// the callee receives, and whose data() is one of its FIELDS.
//
// ``f2c::fortran_array`` and ``f2c::fortran_char`` mirror a native Fortran
// compiler's descriptor byte-for-byte (fortran_descriptor.h,
// fortran_string.h), because a converted unit and a native one share the
// symbol; ``f2c::scalar_ptr`` is the scalar POINTER/ALLOCATABLE form of the
// same idea.  All of them must cross the ABI by ADDRESS, not by their data
// field: passing the field hands the callee a bare character/element buffer
// where it expects the descriptor, which is the very object the mixed build
// exists to agree on.
//
// This has to be a named trait rather than a consequence of the data()
// overload further down, which unwraps ANY type exposing data(): that
// overload is right for the array VIEWS (f2c::arr, slice_proxy, ptr_array —
// non-owning views whose value is a window onto storage) and wrong for a
// descriptor.  Generated code spells the distinction at the call site as
// ``&v`` versus ``f2c_arg(v)``, and the trait is what makes the second
// spelling behave like the first instead of silently passing a data field.
//
// Declared HERE, ahead of the runtime includes below, because each
// implementation header specializes it for its own type while the type is
// complete.
namespace f2c {
template<typename T> struct is_abi_descriptor : std::false_type {};
}   // namespace f2c

// ── Shape trait: array-like (a sequence of elements) vs a single value ──
//
// The accept every whole-array intrinsic is written against: the value
// exposes its element storage as a pointer-returning data() and its element
// count as capacity().  Declared HERE, ahead of the runtime includes,
// because it is the ONE partition between the two halves of a rule that
// lives in two headers — the scalar/whole-object overloads in intrinsics.h
// and the array overloads in array_intrinsics_v2.h must be exactly
// complementary.  Spelled independently they overlap, and a call whose
// argument satisfies both is AMBIGUOUS rather than preferentially resolved
// (the two candidate templates take the same parameter list, `const X&`, so
// partial ordering cannot separate them — measured: `c_sizeof` of an array
// SECTION was ambiguous until this trait was shared).
//
// Note this is a genuinely larger set than "the containers": f2c::fstring<N>
// exposes both members and IS array-like here, which is the right answer for
// a size-in-bytes rule (a character of length N occupies N bytes).
namespace f2c {
template<typename A, typename = void> struct is_array_like : std::false_type {};
template<typename A>
struct is_array_like<A, std::void_t<decltype(std::declval<const A&>().data(),
                                            std::declval<const A&>().capacity())>>
    : std::true_type {};

// The SFINAE-accept form of the same predicate, for the array overloads'
// defaulted template parameter.  Its uses were written against this name
// before the trait moved here, and it remains the ONE statement of the shape.
template<typename A, typename = std::enable_if_t<is_array_like<A>::value>>
using array_like_rank1 = void;

// A STRIDED SECTION of a native-Fortran array descriptor
// (``fortran_array<T,N>::slice_view<R>``) is an array value too, and it
// answers neither of the two shape tests above: it has no
// ``data()``/``capacity()`` (its elements are not contiguous, so a flat data
// pointer would be a fiction) and it is not an ABI descriptor (it never
// crosses the ABI — it is a lowering-side value).  The marker member is what
// its own definition states, so the predicate is one specialization of
// "does this type say it is a section?" rather than a name test.
template<typename A, typename = void>
struct is_array_section : std::false_type {};
template<typename A>
struct is_array_section<A,
    std::enable_if_t<std::decay_t<A>::_f2c_is_array_section>>
    : std::true_type {};

// The same idea for the ELEMENT type: an array-like container that states
// ``value_type`` describes a sequence of elements of that type, which is what
// a by-element consumer (bytes-of-an-array rules) needs to name.  A
// CHARACTER-array VIEW (``fstrs_view``) has ``data()``/``capacity()`` but no
// single element type — its elements are CHARACTER(LEN=n), whose width is a
// runtime fact — so it is not one of these.
template<typename A, typename = void>
struct is_element_typed_array : std::false_type {};
template<typename A>
struct is_element_typed_array<
    A, std::void_t<typename std::decay_t<A>::value_type>>
    : std::bool_constant<is_array_like<std::decay_t<A>>::value> {};
}   // namespace f2c

namespace f2c {

// ── ALLOCATE's STAT=, and the already-allocated error condition ──────────
// F2018 7.5.6.3 (16.9.29): executing an ALLOCATE for an object that is
// ALREADY ALLOCATED is an ERROR CONDITION.  With ``STAT=`` present the stat
// variable is assigned a POSITIVE value and NOTHING ELSE CHANGES — the
// object keeps its shape, its lower bounds and its elements.  Without
// ``STAT=`` the program is in error (both reference compilers terminate:
// gfortran prints "Attempting to allocate already allocated variable",
// ifx exits 151).
//
// Two facts have to meet, and they live in different layers.  The object's
// ALLOCATED STATE is the container's own (a descriptor's data pointer, an
// owning ``arr``'s storage), so the allocation entry points — ``arr::resize``
// and ``fortran_array``'s resize family — are the only places that can see
// it.  Whether the statement that reached them carries ``STAT=`` is a
// property of the ALLOCATE STATEMENT, whose authority is the HIR the lowering
// reads.  The lowering therefore STATES it, once per allocation call, at the
// ALLOCATE site (``f2c::alloc_stat_scope``), and the entry point reads it
// while that call runs.
//
// ``alloc_stat_has_stat`` false means "no reporter" — either no STAT=, or no
// ALLOCATE statement at all (an intrinsic assignment, a runtime temporary) —
// and under it the entry points keep their historical meaning, a plain
// (re)size.  That is deliberate: only the STAT= form has an error channel to
// report through, and a no-STAT re-ALLOCATE is an error either way, so the
// permissive half stays for the callers of ``resize`` that are not ALLOCATE.
//
// The flag is thread-local and the guard SAVES/RESTORES, so an ALLOCATE
// reached from inside another ALLOCATE's shape expression (a function call
// in the bounds) cannot clobber the outer statement's answer.
//
// The status VALUE is the reference compiler's, never an invented constant —
// the same per-ABI split io.h uses for its own status codes (gfortran's
// OPEN/NEW is 17 and OLD 2 where ifx's are 10 and 29).  Measured for this
// condition: gfortran 13 → 5014, ifx 2021 → 151.  A program that PRINTS the
// value therefore diverges between the two references by design, exactly as
// it does under the references themselves; a program that tests the SIGN —
// the standard's only requirement, and what the gap test asserts — matches
// both.
#if defined(F2C_ABI_IFORT)
inline constexpr int alloc_stat_already_allocated = 151;
#else
inline constexpr int alloc_stat_already_allocated = 5014;
#endif

inline thread_local bool alloc_stat_has_stat = false;

// ── ALLOCATE/DEALLOCATE's ERRMSG=: the text that goes with a status ─────
// F2018 R928/R933: when ``ERRMSG=`` appears (STAT= is then required), a
// nonzero status comes with an explanatory message that the variable
// receives.  The status VALUE is the runtime's — each allocation/release
// entry point returns it — so the message that explains it is stated in the
// same place, once.  The wording is the reference compiler's: it is
// observable output (gap_dg_deallocate_alloc_opt_3 compares it), and the
// two references word it differently exactly as they number it differently,
// so the text follows the same per-ABI split as the status.
inline const char* alloc_stat_message(int status) {
    if (status == alloc_stat_already_allocated) {
#ifdef F2C_ABI_IFORT
        return "Attempt to allocate an already allocated object";
#else
        return "Attempt to allocate an allocated object";
#endif
    }
    // The release entry points report 1 for "nothing to release" — the
    // value gfortran assigns to STAT= for DEALLOCATE of an unallocated
    // object (measured; see f2c::deallocate's return).
    if (status == 1) {
        return "Attempt to deallocate an unallocated object";
    }
    return "";
}

// RAII: "the allocation call now running belongs to a statement with STAT=
// (or does not)".  The lowering states it once per allocation call, as a
// temporary inside a comma expression — ``(f2c::alloc_stat_scope(true),
// x.resize(n))`` — so the span is the full expression that IS that call, and
// the guard is restored (not just cleared) on the way out, so nesting is
// answered by the innermost statement.
class alloc_stat_scope {
public:
    explicit alloc_stat_scope(bool present) : _saved(alloc_stat_has_stat) {
        alloc_stat_has_stat = present;
    }
    ~alloc_stat_scope() { alloc_stat_has_stat = _saved; }
    alloc_stat_scope(const alloc_stat_scope&) = delete;
    alloc_stat_scope& operator=(const alloc_stat_scope&) = delete;

private:
    bool _saved;
};

}   // namespace f2c

// ── Intrinsic function wrappers ──
#include "f2c_ptr_array.h"
#include "f2c_null.h"
#include "f2c_scalar_ptr.h"
#include "intrinsics.h"

// ── Native-Fortran array descriptor binding (ALLOCATABLE module vars) ──
#include "fortran_descriptor.h"

// ── Column-major array access ──
#define F2C_IDX2(i, j, d1) (((j)-1)*(d1) + ((i)-1))
#define F2C_IDX3(i, j, k, d1, d2) (((k)-1)*(d1)*(d2) + ((j)-1)*(d1) + ((i)-1))

// ── Fixed-size COMMON block array wrapper ─────────────────────
// Wraps a C array with Fortran semantics: scalar broadcast assignment,
// write_list compatibility (.data()/.capacity()), and 0-based [].

namespace f2c {

// ── Non-owning COMMON block reference for scalars ────────────
// Provides transparent access to a T stored at an offset within
// a COMMON block buffer.  Implicitly converts to T& so it can
// be used anywhere a plain T or T& is expected.
template<typename T>
struct common_ref {
    using value_type = T;
    T* _ptr;

    common_ref() : _ptr(nullptr) {}

    // Bind to COMMON block memory at base+offset, updating offset.
    //
    // The member starts on its type's NATURAL alignment boundary — a Fortran
    // compiler places COMMON members that way (``COMMON I, X`` with INTEGER
    // I and REAL(8) X binds X at byte 8, not 4), and the block layout the
    // generator computes applies the same rule, so the sequential offsets
    // here must reproduce it.  ``alignof(T)`` IS that alignment for every
    // shape reaching this binder: a fundamental type aligns on its size, a
    // COMPLEX on its REAL component's size, CHARACTER on 1, a derived type
    // on its strictest component's.
    void _bind(char* base, int& offset) {
        constexpr int _align = (int)alignof(T) > 0 ? (int)alignof(T) : 1;
        offset = (offset + _align - 1) / _align * _align;
        _ptr = reinterpret_cast<T*>(base + offset);
        offset += static_cast<int>(sizeof(T));
    }

    // Transparent access: behaves like T&
    operator T&()             { return *_ptr; }
    operator const T&() const { return *_ptr; }
    T& operator=(const T& v)  { *_ptr = v; return *_ptr; }

    // common_ref-to-common_ref assignment copies the VALUE, not the pointer.
    // Without this, the implicit copy-assignment operator copies _ptr (pointer
    // aliasing), breaking COMMON blocks that have separate common_ref instances.
    common_ref& operator=(const common_ref& other) {
        *_ptr = *other._ptr;
        return *this;
    }

    // Cross-type assignment: common_ref<T> = common_ref<U>
    // Fortran allows implicit conversion between compatible types (e.g. COMPLEX = REAL
    // sets the imaginary part to zero). Without this, assignments like
    // common_ref<f2c_c8> = common_ref<float> fail to compile.
    template<typename U>
    common_ref& operator=(const common_ref<U>& other) {
        *_ptr = static_cast<T>(*other._ptr);
        return *this;
    }

    // Allow use in boolean contexts (if, while, etc.) for integer/logical types
    explicit operator bool() const { return static_cast<bool>(*_ptr); }

    // Allow ptr resolution
    T* operator&() { return _ptr; }

    // Forward len() for string types (needed by write.h)
    // Only enabled when T has a len() method
    template<typename U = T>
    auto len() const -> decltype(std::declval<U>().len(), size_t()) { return _ptr->len(); }

    // Forward the section notation for string members.  A CHARACTER member
    // of a COMMON block is subscripted the way Fortran writes it —
    // ``HDR(1:4)`` — and the emitter renders that as braces for every
    // string type but this wrapper, which reached the string's own
    // ``operator()`` through ``operator T&`` before the section operator
    // existed on it.  Delegating keeps COMMON members written exactly like
    // module and local CHARACTER variables.
    template<typename U = T>
    auto operator()(std::initializer_list<int> il)
        -> decltype(std::declval<U>()(il)) {
        return (*_ptr)(il);
    }
    template<typename U = T>
    auto operator()(std::initializer_list<int> il) const
        -> decltype(std::declval<const U&>()(il)) {
        return (*_ptr)(il);
    }

    // (No substr()/substr_from() forwarding: lowering writes a section the
    // way Fortran does — ``hdr(2:4)`` — and that reaches the string's own
    // operator() through ``operator T&`` or the section operator above.
    // Measured: zero call sites in generated code.)
};

// common_ref<T> overloads for intrinsics that use template argument deduction.
// Without these, pow_int(common_ref<T>, int) would deduce T=common_ref<T> and fail.
template<typename T>
inline T pow_int(common_ref<T> x, f2c_i4 m) {
    return f2c::pow_int(static_cast<T>(x), m);
}

// The type-INQUIRY intrinsics deduce their result from the ARGUMENT's type,
// and a by-value template parameter deduces the WRAPPER: `huge(common_ref<int>)`
// bound T = common_ref<int> and returned a default-constructed wrapper whose
// _ptr is null, so the assignment that consumed it dereferenced null
// (measured: SIGSEGV in `b = HUGE(b)` for INTEGER b in a COMMON block).
// Fortran's argument is the member's VALUE type, so these unwrap it.
template<typename T>
inline T huge(common_ref<T> x) { return f2c::huge(static_cast<T>(x)); }
template<typename T>
inline T tiny(common_ref<T> x) { return f2c::tiny(static_cast<T>(x)); }
template<typename T>
inline T epsilon(common_ref<T> x) { return f2c::epsilon(static_cast<T>(x)); }

// ── common_ref<T> comparisons ────────────────────────────────────
// The same deduction limitation as pow_int above, for `==` / `!=`.  A type
// whose comparison is a MEMBER operator template (fstring / fstring_view)
// finds NO candidate at all when the other operand is wrapped: deduction does
// not consider common_ref's `operator T&()`, and the built-in operators need
// arithmetic or pointer operands.  Observed live, in the file every LAPACK
// test driver links (TESTING/EIG/xerbla.f, where the expected subroutine name
// lives in a COMMON block):
//
//     xerbla_64.cpp:37: error: no match for 'operator!=' (operand types are
//       'f2c::fstring<0>' and 'f2c::common_ref<f2c::fstring<32> >')
//
// The trait lives HERE, beside the wrapper it describes, and is the single
// definition — write.h used to carry its own copy, which is a redefinition
// the moment both are visible in one translation unit.
template<typename T> struct is_common_ref : std::false_type {};
template<typename T> struct is_common_ref<common_ref<T>> : std::true_type {};

// The operand that is NOT a common_ref is constrained by SFINAE so these can
// never compete with the built-in operators: two wrapped values still compare
// through `operator T&()` exactly as before, and wrapping does not change how
// a scalar comparison resolves.
//
// The wrapped side is unwrapped and compared in the MEMBER's operand order
// (`b == value`, not `value == b`) — `fstring_view` declares the comparison
// against `fstring<M>` and `fstring<M>` does not declare the reverse, so only
// one of the two orders has a candidate.  `==` / `!=` are symmetric, so the
// reversal is invisible; no other operator is defined here, because an
// asymmetric one would make the reversal observable.
template<typename T, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value>>
inline bool operator==(const common_ref<T>& a, const U& b) {
    return b == static_cast<const T&>(a);
}
template<typename T, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value>>
inline bool operator==(const U& a, const common_ref<T>& b) {
    return a == static_cast<const T&>(b);
}
template<typename T, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value>>
inline bool operator!=(const common_ref<T>& a, const U& b) {
    return b != static_cast<const T&>(a);
}
template<typename T, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value>>
inline bool operator!=(const U& a, const common_ref<T>& b) {
    return a != static_cast<const T&>(b);
}

// ── VALUE comparisons with a descriptor operand ────────────────
//
// ``str /= 'abc'`` where ``str`` is a CHARACTER ALLOCATABLE/POINTER: the
// statement compares the POINTEE's value, which is what the conversion
// operator above does everywhere else.  It cannot be reached through that
// conversion here, because C++ looks up a MEMBER ``operator!=`` only in the
// LEFT operand's class — ``scalar_ptr`` has none for a value, so the
// ``fstring`` members were never candidates and the comparison had no match
// at all (gap_dg_allocatable_scalar_8).
//
// Shape-keyed (``is_scalar_ptr``) like the logical operators below, and
// constrained on the comparison actually EXISTING between the two value
// types, so a descriptor of an element type with no such operator simply
// finds no candidate instead of failing to instantiate.  ``nullptr`` is
// excluded because the member overloads above state that comparison (a
// null test, not a pointee read).
template<typename T, typename U,
         std::enable_if_t<!is_scalar_ptr<std::decay_t<U>>::value
                          && !std::is_same_v<std::decay_t<U>, std::nullptr_t>
                          && !std::is_same_v<std::decay_t<U>, std::nullptr_t>
                          && !is_common_ref<std::decay_t<U>>::value,
                          int> = 0>
inline auto operator==(const scalar_ptr<T>& a, const U& b)
    -> decltype(static_cast<const T&>(a) == b) {
    return static_cast<const T&>(a) == b;
}
template<typename T, typename U,
         std::enable_if_t<!is_scalar_ptr<std::decay_t<U>>::value
                          && !std::is_same_v<std::decay_t<U>, std::nullptr_t>
                          && !is_common_ref<std::decay_t<U>>::value,
                          int> = 0>
inline auto operator!=(const scalar_ptr<T>& a, const U& b)
    -> decltype(static_cast<const T&>(a) != b) {
    return static_cast<const T&>(a) != b;
}
template<typename T, typename U,
         std::enable_if_t<!is_scalar_ptr<std::decay_t<U>>::value
                          && !std::is_same_v<std::decay_t<U>, std::nullptr_t>
                          && !is_common_ref<std::decay_t<U>>::value,
                          int> = 0>
inline auto operator==(const U& a, const scalar_ptr<T>& b)
    -> decltype(a == static_cast<const T&>(b)) {
    return a == static_cast<const T&>(b);
}
template<typename T, typename U,
         std::enable_if_t<!is_scalar_ptr<std::decay_t<U>>::value
                          && !std::is_same_v<std::decay_t<U>, std::nullptr_t>
                          && !is_common_ref<std::decay_t<U>>::value,
                          int> = 0>
inline auto operator!=(const U& a, const scalar_ptr<T>& b)
    -> decltype(a != static_cast<const T&>(b)) {
    return a != static_cast<const T&>(b);
}



// common_ref<f2c_l4> overloads for logical operators.
// Without these, `a || b` where both are common_ref<f2c_l4> is ambiguous
// between built-in operator||(bool, bool) and f2c_l4::operator||(f2c_l4, f2c_l4).
inline f2c_l4 operator||(common_ref<f2c_l4> a, common_ref<f2c_l4> b) {
    return static_cast<f2c_l4>(a) || static_cast<f2c_l4>(b);
}
inline f2c_l4 operator&&(common_ref<f2c_l4> a, common_ref<f2c_l4> b) {
    return static_cast<f2c_l4>(a) && static_cast<f2c_l4>(b);
}
inline f2c_l4 operator||(bool a, common_ref<f2c_l4> b) {
    return f2c_l4(a) || static_cast<f2c_l4>(b);
}
inline f2c_l4 operator&&(bool a, common_ref<f2c_l4> b) {
    return f2c_l4(a) && static_cast<f2c_l4>(b);
}
inline f2c_l4 operator||(common_ref<f2c_l4> a, bool b) {
    return static_cast<f2c_l4>(a) || f2c_l4(b);
}
inline f2c_l4 operator&&(common_ref<f2c_l4> a, bool b) {
    return static_cast<f2c_l4>(a) && f2c_l4(b);
}
inline f2c_l4 operator&&(common_ref<f2c_l4> a, f2c_l4 b) {
    return static_cast<f2c_l4>(a) && b;
}
inline f2c_l4 operator||(common_ref<f2c_l4> a, f2c_l4 b) {
    return static_cast<f2c_l4>(a) || b;
}
inline f2c_l4 operator&&(f2c_l4 a, common_ref<f2c_l4> b) {
    return a && static_cast<f2c_l4>(b);
}
inline f2c_l4 operator||(f2c_l4 a, common_ref<f2c_l4> b) {
    return a || static_cast<f2c_l4>(b);
}

// The same set for the 8-byte LOGICAL (the file's default LOGICAL under
// -i8, or an explicit LOGICAL*8) — a DISTINCT type from f2c_l4, so the
// overloads above do not cover it and `a && b` is again ambiguous.
inline f2c_l8 operator||(common_ref<f2c_l8> a, common_ref<f2c_l8> b) {
    return static_cast<f2c_l8>(a) || static_cast<f2c_l8>(b);
}
inline f2c_l8 operator&&(common_ref<f2c_l8> a, common_ref<f2c_l8> b) {
    return static_cast<f2c_l8>(a) && static_cast<f2c_l8>(b);
}
inline f2c_l8 operator||(bool a, common_ref<f2c_l8> b) {
    return f2c_l8(a) || static_cast<f2c_l8>(b);
}
inline f2c_l8 operator&&(bool a, common_ref<f2c_l8> b) {
    return f2c_l8(a) && static_cast<f2c_l8>(b);
}
inline f2c_l8 operator||(common_ref<f2c_l8> a, bool b) {
    return static_cast<f2c_l8>(a) || f2c_l8(b);
}
inline f2c_l8 operator&&(common_ref<f2c_l8> a, bool b) {
    return static_cast<f2c_l8>(a) && f2c_l8(b);
}
inline f2c_l8 operator&&(common_ref<f2c_l8> a, f2c_l8 b) {
    return static_cast<f2c_l8>(a) && b;
}
inline f2c_l8 operator||(common_ref<f2c_l8> a, f2c_l8 b) {
    return static_cast<f2c_l8>(a) || b;
}
inline f2c_l8 operator&&(f2c_l8 a, common_ref<f2c_l8> b) {
    return a && static_cast<f2c_l8>(b);
}
inline f2c_l8 operator||(f2c_l8 a, common_ref<f2c_l8> b) {
    return a || static_cast<f2c_l8>(b);
}

// Fortran bitwise intrinsics: AND, OR, XOR, NOT, IAND, IOR, IEOR
// AND/IAND, OR/IOR, XOR/IEOR are respectively identical (Fortran generic vs specific).
// IAND/IOR/IEOR just forward to AND/OR/XOR.
//
// TEMPLATED on the operand type: a bit operation is defined on the KIND it
// is given, and the result carries that kind.  Fixed at f2c_i4 these silently
// narrowed an 8-byte operand under -i8 — `NOT(0)` folded to 2**31-1 instead
// of 2**63-1 (parameter_has_function).  constexpr so they still fold in
// PARAMETER initializers.
template<typename T> constexpr T bit_and(T a, T b)
    { static_assert(std::is_integral<T>::value, "bitwise op needs an integer"); return a & b; }
template<typename T> constexpr T bit_or(T a, T b) { return a | b; }
template<typename T> constexpr T bit_xor(T a, T b) { return a ^ b; }
template<typename T> constexpr T bit_not(T a) { return static_cast<T>(~a); }
template<typename T> constexpr T bit_iand(T a, T b) { return bit_and<T>(a, b); }
template<typename T> constexpr T bit_ior(T a, T b) { return bit_or<T>(a, b); }
template<typename T> constexpr T bit_ieor(T a, T b) { return bit_xor<T>(a, b); }

// Fortran BTEST(i, pos): test bit at position pos
template<typename T> constexpr f2c_l4 btest(T i, T pos) {
    return f2c_l4((i >> pos) & 1);
}

// Fortran IBCLR(i, pos): clear (set to 0) bit at position pos
template<typename T> constexpr T ibclr(T i, T pos) {
    return static_cast<T>(i & ~(static_cast<T>(1) << pos));
}

// ── Arithmetic IF's three-way test, without relying on a build flag ──
//
// ``IF (e) n,z,p`` branches on the sign of ``e``, and Fortran evaluates ``e``
// in the two's-complement wrap-around arithmetic INTEGER always has.  C++
// makes signed overflow undefined, so a build that carries ``-fwrapv`` is
// needed for the plain ``e < 0`` spelling to keep that meaning — and without
// it g++ at -O2/-O3 rewrites ``a - b < 0`` into ``a < b``, which flips the
// branch exactly when the subtraction wraps (tests/e2e_multi/
// gap_arith_if_overflow_cross_tu, from NASTRAN's xsort2: sort keys built as
// ``SUM + SIGN*2000000000``, so subtracting two opposite-sign keys overflows).
//
// Computing the difference in the UNSIGNED domain and converting back gives
// the same wrapped value with no undefined behaviour, so the comparison holds
// whatever the compiler assumes.  This is the rule Fortran defines, stated
// where it is used, so the generated code no longer depends on a translate-
// wide flag for its meaning.
//
// Only the arithmetic IF routes through these: a plain relational
// ``IF (a - b < 0)`` compares real values and keeps the ordinary operator.
// The operand width is the file's INTEGER width (f2c_i4 or f2c_i8), so the
// helper is a template and wraps in the operand's OWN unsigned type — spelling
// these as ``int`` made the -i8 build compare a truncated difference.
// Two INDEPENDENT operand types: the operands are arbitrary expressions, and
// one side is routinely wider or narrower than the other — a COMMON member
// against an integer literal (``f2c::common_ref<f2c_i8>`` - ``4``), or a REAL
// expression.  The arithmetic IF's expression may be INTEGER *or* REAL, and
// the two cases differ: only INTEGER wraps, so only INTEGER needs the unsigned
// domain.  A REAL difference is decided by its ordinary sign, and routing it
// through ``make_unsigned`` would not even be well-formed.
//
// The difference's type is the operands' arithmetic type, which is NOT always
// ``std::common_type<A, B>``: a COMMON member is a ``common_ref<T>`` proxy that
// hands out a ``T&``, and ``std::common_type`` of two of them is the proxy
// itself — which has no subtraction, so ``static_cast<T>(0)`` would try to
// construct one (NASTRAN curv2.f:247 ``IF (IDOES1 - IDSCR1)``, both COMMON
// members).  A proxy advertises its arithmetic type as ``value_type``; read
// that where it exists, and fall back to the operand itself otherwise (a plain
// scalar is its own arithmetic type).
template<typename T, typename = void>
struct arith_operand { using type = std::decay_t<T>; };

template<typename T>
struct arith_operand<T, std::void_t<typename std::decay_t<T>::value_type>> {
    using type = typename std::decay_t<T>::value_type;
};

template<typename T>
using arith_operand_t =
    typename arith_operand<std::conditional_t<std::is_arithmetic<T>::value,
                                              T, std::decay_t<T>>>::type;

template<typename A, typename B>
inline auto arith_if_neg(A a, B b) -> bool {
    using T = typename std::common_type<arith_operand_t<A>,
                                        arith_operand_t<B>>::type;
    if constexpr (std::is_integral<T>::value) {
        using U = typename std::make_unsigned<T>::type;
        return static_cast<T>(static_cast<U>(static_cast<T>(a))
                              - static_cast<U>(static_cast<T>(b))) < 0;
    } else {
        return static_cast<T>(a) - static_cast<T>(b) < static_cast<T>(0);
    }
}
template<typename A, typename B>
inline auto arith_if_zero(A a, B b) -> bool {
    using T = typename std::common_type<arith_operand_t<A>,
                                        arith_operand_t<B>>::type;
    if constexpr (std::is_integral<T>::value) {
        using U = typename std::make_unsigned<T>::type;
        return static_cast<T>(static_cast<U>(static_cast<T>(a))
                              - static_cast<U>(static_cast<T>(b))) == 0;
    } else {
        return static_cast<T>(a) - static_cast<T>(b) == static_cast<T>(0);
    }
}


// Fortran IBSET(i, pos): set (to 1) bit at position pos
template<typename T> constexpr T ibset(T i, T pos) {
    return static_cast<T>(i | (static_cast<T>(1) << pos));
}


// Fortran ISHFT(i, shift): logical shift. shift>0 → left, shift<0 → right
// Fortran semantics: ISHFT(i, shift) returns 0 when |shift| >= bit_size(i).
template<typename T>
constexpr T ishft(T i, T shift) {
    using UT = typename std::make_unsigned<T>::type;
    constexpr int bits = static_cast<int>(sizeof(T) * 8);
    if (shift > 0) {
        if (shift >= bits) return 0;
        return static_cast<T>(static_cast<UT>(i) << shift);
    } else if (shift < 0) {
        if (-shift >= bits) return 0;
        return static_cast<T>(static_cast<UT>(i) >> -shift);
    }
    return i;
}

// Mixed-width shift/position forms: the shift COUNT is a plain integer
// literal in the common case (`ISHFT(x, 1)`), which cannot deduce against
// the value's kind.  The count is an integer either way and is narrowed to
// the value's type — a shift count beyond the width returns 0 below.
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value &&
                                 !std::is_same<T, S>::value, int>::type = 0>
constexpr f2c_l4 btest(T i, S pos) { return btest(i, static_cast<T>(pos)); }
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value &&
                                 !std::is_same<T, S>::value, int>::type = 0>
constexpr T ibclr(T i, S pos) { return ibclr(i, static_cast<T>(pos)); }
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value &&
                                 !std::is_same<T, S>::value, int>::type = 0>
constexpr T ibset(T i, S pos) { return ibset(i, static_cast<T>(pos)); }
// The RESULT has I's kind, never the count's (F2018 16.9.96 "Result
// Characteristics: same type and type parameters as I"), and the COUNT is an
// integer of any width.  So the mixed form keeps the value operand's type
// and only reads the count — widening the result to `common_type` made
// ``ISHFT(96_1, 2)`` answer a 32-bit 384 where a 1-byte I gives -128, and
// ``ISHFT(-1_1, -1)`` answer 2147483647 where it gives 127
// (gap_dg_ishft_1).  A count of magnitude at least BIT_SIZE(I) still returns
// zero, whatever its own width.
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value &&
                                 !std::is_same<T, S>::value, int>::type = 0>
constexpr T ishft(T i, S shift) {
    using UT = typename std::make_unsigned<T>::type;
    constexpr int bits = static_cast<int>(sizeof(T) * 8);
    if (shift > S(0)) {
        if (shift >= S(bits)) return T(0);
        return static_cast<T>(static_cast<UT>(i)
                              << static_cast<unsigned>(shift));
    } else if (shift < S(0)) {
        if (-shift >= S(bits)) return T(0);
        return static_cast<T>(static_cast<UT>(i)
                              >> static_cast<unsigned>(-shift));
    }
    return i;
}

// Fortran ISHFTC(i, shift [, size]): circular shift of the rightmost `size`
// bits of i, leaving every bit above them untouched (F2018 16.9.94).  SIZE
// defaults to BIT_SIZE(i) and a shift is taken modulo SIZE, so ISHFTC(3, 2, 3)
// is 5, ISHFTC(259, 2, 3) is 261 and ISHFTC(1_4, 31) is -HUGE(1_4).
//
// The result kind is I's kind — NOT the file's default INTEGER — which is why
// this overload set is deduced from the VALUE operand and carries no explicit
// width.  The mapped sibling ISHFT above spells ``f2c::ishft<f2c_i{w}>`` and
// that spelling would be wrong here: under -i8 it widens an explicitly kinded
// ``ISHFTC(1_4, 31)`` to 8 bytes and answers 2**31 where the source, and
// gfortran, say -2**31 (gap_dg_ishft_2).  I's own kind is the authority for
// the result kind, so I is what the deduction keys on.
template<typename T,
         typename std::enable_if<std::is_integral<T>::value, int>::type = 0>
constexpr T ishftc(T i, T shift, T size) {
    using UT = typename std::make_unsigned<T>::type;
    constexpr int bits = static_cast<int>(sizeof(T) * 8);
    const int n = static_cast<int>(size);
    if (n <= 0) return 0;
    const UT u = static_cast<UT>(i);
    const UT field = n >= bits ? static_cast<UT>(~UT(0))
                               : static_cast<UT>(~UT(0) >> (bits - n));
    long long s = static_cast<long long>(shift) % n;
    if (s < 0) s += n;
    const UT low = static_cast<UT>(u & field);
    const UT rot = s == 0 ? low
        : static_cast<UT>(static_cast<UT>((low << s) | (low >> (n - s))) & field);
    return static_cast<T>(static_cast<UT>(u & static_cast<UT>(~field)) | rot);
}

// SIZE omitted: the whole value is the field.
template<typename T,
         typename std::enable_if<std::is_integral<T>::value, int>::type = 0>
constexpr T ishftc(T i, T shift) {
    return ishftc<T>(i, shift, static_cast<T>(sizeof(T) * 8));
}

// The shift count and SIZE are plain integer literals in the common case
// (``ISHFTC(i, 2)``), which cannot deduce against the value's kind — the same
// deduction gap `ishft(T, S)` above was added for.  Unlike ISHFT's, the result
// must stay I's type while the counts are narrowed to it, so these share the
// single `T` of the three-argument form rather than taking common_type.
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value &&
                                 !std::is_same<T, S>::value, int>::type = 0>
constexpr T ishftc(T i, S shift) {
    return ishftc<T>(i, static_cast<T>(shift), static_cast<T>(sizeof(T) * 8));
}
template<typename T, typename S, typename U,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value &&
                                 std::is_integral<U>::value &&
                                 (!std::is_same<S, T>::value ||
                                  !std::is_same<U, T>::value), int>::type = 0>
constexpr T ishftc(T i, S shift, U size) {
    return ishftc<T>(i, static_cast<T>(shift), static_cast<T>(size));
}

// Fortran MASKL(I [, KIND]) / MASKR(I [, KIND]): an INTEGER(KIND) whose
// leftmost (MASKL) / rightmost (MASKR) I bits are 1 and every other bit is 0
// (F2018 16.9.126 / 16.9.127).  I must lie in [0, BIT_SIZE(I)]; the two ends
// agree with gfortran (MASKL(0) is 0, MASKL(13) is -524288 = 0xFFF80000 and
// MASKL(32) is -1 for a 4-byte I; MASKR(13) is 8191).
//
// The result kind follows I's kind, like ISHFTC — and a KIND selector, which
// reaches here only in its positional spelling (``MASKL(i, 4)``; the keyword
// form is a type selector the lowering drops), is accepted and ignored.  That
// is the same choice ``f2c::nint(x, KIND)`` already makes in intrinsics.h: the
// runtime integer type carries the width the generator's type layer chose.
// The integral constraint is not decoration: it keeps the ARRAY overloads
// (array_intrinsics_v2.h) the unique match when I is an ``arr`` — without it
// ``maskl(arr, 4)`` is viable here too, with T deduced as the container, and
// the two templates would be ambiguous.
template<typename T,
         typename std::enable_if<std::is_integral<T>::value, int>::type = 0>
constexpr T maskl(T i) {
    using UT = typename std::make_unsigned<T>::type;
    constexpr int bits = static_cast<int>(sizeof(T) * 8);
    const long long n = static_cast<long long>(i);
    if (n <= 0) return 0;
    if (n >= bits) return static_cast<T>(~UT(0));
    return static_cast<T>(static_cast<UT>(
        static_cast<UT>(~UT(0)) << (bits - static_cast<int>(n))));
}
template<typename T,
         typename std::enable_if<std::is_integral<T>::value, int>::type = 0>
constexpr T maskr(T i) {
    using UT = typename std::make_unsigned<T>::type;
    constexpr int bits = static_cast<int>(sizeof(T) * 8);
    const long long n = static_cast<long long>(i);
    if (n <= 0) return 0;
    if (n >= bits) return static_cast<T>(~UT(0));
    return static_cast<T>(static_cast<UT>(
        static_cast<UT>(~UT(0)) >> (bits - static_cast<int>(n))));
}
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value, int>::type = 0>
constexpr T maskl(T i, S) { return f2c::maskl(i); }
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value, int>::type = 0>
constexpr T maskr(T i, S) { return f2c::maskr(i); }

// ── BIT_SIZE / LEADZ / TRAILZ / POPCNT — integer bit inquiries ──
//
// All four answer the DEFAULT integer kind (F2018 16.9.34/16.9.117/
// 16.9.192/16.9.158), which appears nowhere in the argument, so the CALLER
// names that width — ``f2c::leadz<f2c_i4>(i)`` — exactly as NINT/LEN/
// EXPONENT do; the entries in intrinsics.py carry the ``{w}`` spelling.
// The BIT WIDTH each one counts over is the ARGUMENT's, read from its own
// type, so no width is written down here.  Measured against gfortran:
// LEADZ(64_1)=1, LEADZ(64)=25, LEADZ(64_8)=57, TRAILZ(-108_1)=2,
// TRAILZ(0)=BIT_SIZE, BIT_SIZE(1_1)=8, BIT_SIZE(1_8)=64, POPCNT(255)=8.
//
// Counting goes through the UNSIGNED type of the same width, which is what
// makes LEADZ(-1)=TRAILZ(-1)=0 (the sign bit is set) instead of reading the
// sign or going through a signed shift.
template<typename R, typename T>
inline R bit_size(T) { return static_cast<R>(sizeof(T) * 8); }

template<typename R, typename T>
inline R leadz(T x) {
    using U = typename std::make_unsigned<T>::type;
    constexpr int n = static_cast<int>(sizeof(T) * 8);
    const U u = static_cast<U>(x);
    int c = 0;
    for (int k = n - 1; k >= 0; --k) { if ((u >> k) & U(1)) break; ++c; }
    return static_cast<R>(c);
}

template<typename R, typename T>
inline R trailz(T x) {
    using U = typename std::make_unsigned<T>::type;
    constexpr int n = static_cast<int>(sizeof(T) * 8);
    const U u = static_cast<U>(x);
    int c = 0;
    for (int k = 0; k < n; ++k) { if ((u >> k) & U(1)) break; ++c; }
    return static_cast<R>(c);
}

template<typename R, typename T>
inline R popcnt(T x) {
    using U = typename std::make_unsigned<T>::type;
    constexpr int n = static_cast<int>(sizeof(T) * 8);
    const U u = static_cast<U>(x);
    int c = 0;
    for (int k = 0; k < n; ++k) if ((u >> k) & U(1)) ++c;
    return static_cast<R>(c);
}

// ── SHIFTL / SHIFTR — shift I by a COUNT of any integer kind ────
//
// Both keep I's kind (F2018 16.9.179/16.9.181), so — like ISHFTC above —
// the deduction keys on the VALUE operand and the count is narrowed into
// that width, NOT taken as common_type: SHIFTL(1_1, 3) is 8_1, an 8-bit
// result.  Measured against gfortran: SHIFTL(1_8,3)=8, SHIFTL(1_1,3)=8,
// SHIFTR(-8_8,1)=9223372036854775804, SHIFTR(-8_1,1)=124.
//
// The last two are load-bearing: SHIFTR is a LOGICAL right shift despite
// the name — ZEROS are shifted in, not copies of the sign bit — so it is
// the UNSIGNED shift of the same width, and spelling it ``i >> s`` on a
// signed T answers -4 where gfortran answers 124 for the 1-byte case.
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value, int>::type = 0>
constexpr T shiftl(T i, S count) {
    using U = typename std::make_unsigned<T>::type;
    constexpr int n = static_cast<int>(sizeof(T) * 8);
    const long long s = static_cast<long long>(count);
    if (s <= 0) return static_cast<T>(static_cast<U>(i));
    if (s >= n) return 0;
    return static_cast<T>(
        static_cast<U>(static_cast<U>(i) << static_cast<int>(s)));
}
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value, int>::type = 0>
constexpr T shiftr(T i, S count) {
    using U = typename std::make_unsigned<T>::type;
    constexpr int n = static_cast<int>(sizeof(T) * 8);
    const long long s = static_cast<long long>(count);
    if (s <= 0) return static_cast<T>(static_cast<U>(i));
    if (s >= n) return 0;
    return static_cast<T>(
        static_cast<U>(static_cast<U>(i) >> static_cast<int>(s)));
}

// ── BGE / BGT / BLE / BLT — bit-sequence comparisons ────────────
//
// F2018 16.9.29-32: I and J are compared as SEQUENCES OF BITS, i.e. as
// UNSIGNED values of the width they are already declared with.  Measured
// against gfortran: BGE(HUGE(1_1), 128_1) is FALSE (127 < 128, though the
// second operand's bit pattern 0x80 has SIGNED value -128) and
// BLT(-1_1, 0_1) is FALSE (0xFF > 0x00).  A signed comparison is the exact
// opposite answer in both cases.  The result is the default LOGICAL, which
// is the ``bool`` the LGE/LLE family already answers with.
template<typename U, typename X>
constexpr U as_unsigned(X x) {
    return static_cast<U>(static_cast<typename std::make_unsigned<X>::type>(x));
}
template<typename A, typename B>
constexpr bool bge(A a, B b) {
    using U = typename std::common_type<typename std::make_unsigned<A>::type,
                                        typename std::make_unsigned<B>::type>::type;
    return as_unsigned<U>(a) >= as_unsigned<U>(b);
}
template<typename A, typename B>
constexpr bool bgt(A a, B b) {
    using U = typename std::common_type<typename std::make_unsigned<A>::type,
                                        typename std::make_unsigned<B>::type>::type;
    return as_unsigned<U>(a) > as_unsigned<U>(b);
}
template<typename A, typename B>
constexpr bool ble(A a, B b) {
    using U = typename std::common_type<typename std::make_unsigned<A>::type,
                                        typename std::make_unsigned<B>::type>::type;
    return as_unsigned<U>(a) <= as_unsigned<U>(b);
}
template<typename A, typename B>
constexpr bool blt(A a, B b) {
    using U = typename std::common_type<typename std::make_unsigned<A>::type,
                                        typename std::make_unsigned<B>::type>::type;
    return as_unsigned<U>(a) < as_unsigned<U>(b);
}

// Mixed INTEGER widths: an 8-byte value with a 4-byte count (or the reverse)
// — the two are distinct types now, so the same deduction gap applies.
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value &&
                                 !std::is_same<T, S>::value, int>::type = 0>
constexpr typename std::common_type<T, S>::type bit_iand(T a, S b)
    { using R = typename std::common_type<T, S>::type; return bit_iand<R>(static_cast<R>(a), static_cast<R>(b)); }
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value &&
                                 !std::is_same<T, S>::value, int>::type = 0>
constexpr typename std::common_type<T, S>::type bit_ior(T a, S b)
    { using R = typename std::common_type<T, S>::type; return bit_ior<R>(static_cast<R>(a), static_cast<R>(b)); }
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value &&
                                 !std::is_same<T, S>::value, int>::type = 0>
constexpr typename std::common_type<T, S>::type bit_ieor(T a, S b)
    { using R = typename std::common_type<T, S>::type; return bit_ieor<R>(static_cast<R>(a), static_cast<R>(b)); }
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value &&
                                 !std::is_same<T, S>::value, int>::type = 0>
constexpr typename std::common_type<T, S>::type bit_and(T a, S b)
    { using R = typename std::common_type<T, S>::type; return bit_and<R>(static_cast<R>(a), static_cast<R>(b)); }
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value &&
                                 !std::is_same<T, S>::value, int>::type = 0>
constexpr typename std::common_type<T, S>::type bit_or(T a, S b)
    { using R = typename std::common_type<T, S>::type; return bit_or<R>(static_cast<R>(a), static_cast<R>(b)); }
template<typename T, typename S,
         typename std::enable_if<std::is_integral<T>::value &&
                                 std::is_integral<S>::value &&
                                 !std::is_same<T, S>::value, int>::type = 0>
constexpr typename std::common_type<T, S>::type bit_xor(T a, S b)
    { using R = typename std::common_type<T, S>::type; return bit_xor<R>(static_cast<R>(a), static_cast<R>(b)); }


// ── Hollerith constant helper ──────────────────────────────
// Packs characters from a string literal into the target type,
// preserving the bit pattern (as Fortran does).
//   - For integral types: little-endian byte packing via bit shifts (constexpr-capable)
//   - For floating-point types: direct memcpy of the bytes into the value
// Usage: f2c::hollerith<f2c_i4>("UNPA")
//        f2c::hollerith<f2c_r4>("EDGT")
template<typename T, int N, std::enable_if_t<std::is_integral_v<T>, int> = 0>
constexpr T hollerith(const char (&s)[N]) {
    T val = 0;
    int i = 0;
    // Pack provided characters into lower bytes
    for (; i < N - 1 && i < static_cast<int>(sizeof(T)); ++i) {
        val |= static_cast<T>(static_cast<unsigned char>(s[i])) << (i * 8);
    }
    // Pad remaining bytes with spaces (0x20) to match Fortran convention
    for (; i < static_cast<int>(sizeof(T)); ++i) {
        val |= static_cast<T>(0x20) << (i * 8);
    }
    return val;
}

template<typename T, int N, std::enable_if_t<std::is_floating_point_v<T>, int> = 0>
inline T hollerith(const char (&s)[N]) {
    // Pad remaining bytes with spaces (0x20) to match Fortran's Hollerith
    // convention, mirroring the integral specialization above.
    T val;
    std::memset(&val, 0x20, sizeof(T));
    size_t n = (N - 1 < sizeof(T)) ? N - 1 : sizeof(T);
    std::memcpy(&val, s, n);
    return val;
}

// ── COMMON block binder with comma-operator chaining ────────
// Usage:  F2C_COMMON(com), num, val;
// The macro creates a common_binder; each , var invokes var._bind().
struct common_binder {
    char* _base;
    int _offset;

    explicit common_binder(char* base) : _base(base), _offset(0) {}

    template<typename T>
    common_binder& operator,(T& var) {
        var._bind(_base, _offset);
        return *this;
    }
};

namespace detail {

// ── Type-erased integer sink ─────────────────────────────────
// An INQUIRE specifier (``INQUIRE(unit, NUMBER=n)``) writes into a variable
// of the DECLARED type — f2c_i4 or f2c_i8 — which is now fixed per
// declaration rather than by a build-time default-kind macro.  Binding a
// writer chosen from that type stores through the correct width instead of
// reinterpreting an f2c_i8 slot as int*.
struct int_sink {
    void* _ptr = nullptr;
    void (*_put)(void*, long long) = nullptr;
    long long _last = 0;   // what assign() last stored, for a read-back
    // The BOUND TARGET's storage width.  Some INQUIRE answers are stated in
    // terms of the kind the query asks for rather than in ones (gfortran's
    // unconnected-sequential RECL is ``huge(0_8) - huge(0_4) - 1`` for an
    // 8-byte target and ``huge(0)`` for a 4-byte one), so the width must
    // travel with the binding — the emitted call already knows it.
    size_t _width = 0;

    bool bound() const { return _ptr != nullptr; }
    size_t width() const { return _width; }

    template<typename T>
    void bind(T& v) {
        _ptr = &v;
        _width = sizeof(T);
        _put = [](void* p, long long x) {
            *static_cast<T*>(p) = static_cast<T>(x);
        };
    }

    void assign(long long x) {
        _last = x;
        if (_put) _put(_ptr, x);
    }
    long long value() const { return _last; }
};

// A LOGICAL target of the declared width (f2c_l4 or f2c_l8).  Storing
// through a fixed f2c_l4* would write 4 bytes into an 8-byte target under
// -i8 — the width is now part of the declaration, so the sink records it.
struct logical_sink {
    void* _ptr = nullptr;
    void (*_put)(void*, bool) = nullptr;

    bool bound() const { return _ptr != nullptr; }

    template<typename T>
    void bind(T& v) {
        _ptr = &v;
        _put = [](void* p, bool x) { *static_cast<T*>(p) = T(x ? F2C_LOGICAL_TRUE_4 : 0); };
    }

    void assign(bool x) {
        if (_put) _put(_ptr, x);
    }
};

} // namespace detail

} // namespace f2c

namespace f2c {
// ═══════════════════════════════════════════════════════════════
//  Which object a descriptor actual hands over — the DUMMY decides
//
//  F2018 15.5.2.4: a dummy is associated with its effective argument, and
//  a POINTER/ALLOCATABLE actual has TWO objects that could be meant — the
//  descriptor and the target it designates.  Which one crosses the
//  boundary is a property of the DUMMY the actual binds, never of the
//  actual's own type:
//
//    * a dummy that is itself ALLOCATABLE/POINTER receives the DESCRIPTOR
//      OBJECT — the callee's declaration decides, so its ``void*`` must be
//      the descriptor's own address: ``descriptor_object(p)``;
//    * EVERY other dummy associates with the TARGET, so its ``void*`` must
//      be the pointee's address: ``target_object(p)``.  That includes an
//      implicit interface (an EXTERNAL / INTERFACE-less callee), whose
//      dummy carries no ALLOCATABLE or POINTER attribute at all and is
//      therefore the plain case — measured, gfortran's ``-fdump-tree-
//      original`` emits ``plainx (x, &r)`` (the target) for ``CALL
//      PLAINX(X, R)`` on ``integer, allocatable :: x`` with ``EXTERNAL
//      PLAINX``, and ``plain (l)`` for a defined plain dummy.  Reading
//      the descriptor there hands the callee its pointer bytes as the
//      value — a silent wrong answer, not a compile error.
//
//  gfortran's own lowering states both (``-fdump-tree-original``):
//  ``call plain(l)`` on ``integer, allocatable :: l`` emits ``plain (l)``,
//  ``call descd(l)`` on an ALLOCATABLE dummy emits ``descd (&l)`` — the
//  same split, one spelling per answer.
//
//  Why functions and not more types: the two answers must be tellable
//  apart at the CALL SITE by an expression, and the selection is made
//  where the callee's declaration is known (the ABI layer), not by
//  overload resolution over the actual alone.  They sit here, beside the
//  descriptor vocabulary (``is_abi_descriptor``) and ``f2c_arg``, so the
//  two objects an actual can hand over are read in one place.
// ═══════════════════════════════════════════════════════════════

// The descriptor's designated object — what every dummy that is not itself
// a descriptor associates with.
//
// Constrained to ``scalar_ptr`` because that is the descriptor shape whose
// ``data()`` is NOT its ABI object: the pointer-array and native-descriptor
// containers associate through the data pointer every array path already
// passes (``f2c_arg``'s view overload), and deleting the pointer leaves
// nothing of the descriptor to hand over.  The set this produces therefore
// matches the set the classifier calls ``descriptor``
// (``cpp_types.is_scalar_descriptor_type``).  A shape outside it fails to
// COMPILE here rather than silently unwrapping to whatever ``.data()``
// returns — the net that keeps this arm from being applied to an object the
// classifier did not mean.
//
// Taking ``const scalar_ptr<T>&`` (not a bare ``T&``) is what lets a const
// descriptor bind it: the ABI deref block restores an INTENT(IN) dummy as
// ``const T&``, and the association is with the target regardless of the
// caller-side cv-qualification.
template<typename T>
inline void* target_object(const scalar_ptr<T>& p) {
    return const_cast<void*>(static_cast<const volatile void*>(
        static_cast<const void*>(p.ptr_)));
}

// A CHARACTER POINTER's designated object — the address the association
// holds.  It is the same question the scalar_ptr overload above answers, and
// the same answer: a non-descriptor dummy associates with the TARGET, so a
// pointer actual hands over the target's address, not the pointer object.
// ``data()`` is reached after ``fstring_view`` is complete (a template must
// not require it here), so the body is defined below the runtime includes.
template<typename T, std::enable_if_t<
             std::is_same_v<std::decay_t<T>, fstring_view>, int> = 0>
inline void* target_object(const T& v);
// The VALUE a scalar descriptor designates, copied out.
//
// A parenthesized actual is an EXPRESSION (F2018 R1520), so ``(p)`` binds the
// dummy to the POINTEE'S VALUE in a temporary — neither ``target_object``
// (the pointee's address, which aliases the caller's object) nor
// ``descriptor_object`` (the descriptor).  The caller's own write test is
// ``tryme((k), k)``: the callee's store through the second actual must not be
// visible through the first (gap_dg_parens_3).
template<typename T>
inline T target_value(const scalar_ptr<T>& p) { return *p.ptr_; }

// The descriptor OBJECT itself, as the ``void*`` the ABI slot carries.
//
// Constrained by the same trait that makes ``f2c_arg`` hand a descriptor
// over by address, so it accepts EVERY descriptor type (scalar_ptr, the
// deferred-length character descriptor, the native-Fortran and pointer
// arrays, the class descriptor) and refuses anything else at compile time.
// ``std::decay_t`` so a const descriptor — the INTENT(IN) case the whole
// adapter exists for, where ``&d`` would be ``const T*`` and could not bind
// the callee's ``void*`` — satisfies it too.
template<typename T, typename D = std::decay_t<T>,
         std::enable_if_t<is_abi_descriptor<D>::value, int> = 0>
inline void* descriptor_object(T& d) {
    return const_cast<void*>(static_cast<const volatile void*>(
        static_cast<const void*>(&d)));
}

// A CHARACTER POINTER's (address, length) object: the association IS the
// object its ``void*`` slot carries, exactly like the descriptors above —
// but ``fstring_view`` is ALSO the assumed-length CHARACTER parameter view,
// whose slot is the caller's character buffer.  So it cannot join the
// ``is_abi_descriptor`` set (that would send every ``CHARACTER*(*)`` actual
// by the address of its view object instead of its bytes); the two callers
// name the object explicitly instead, and this overload is the descriptor
// one.  ``is_scalar_descriptor_type`` is the layer that knows which Fortran
// declaration is which.
inline void* descriptor_object(fstring_view& v) {
    return const_cast<void*>(static_cast<const volatile void*>(
        static_cast<const void*>(&v)));
}
// The same for a CALL RESULT (``call addprefix(f())``): a temporary bound to
// a reference parameter lives until the end of the full-expression, which is
// the call — the identical argument ``f2c_arg``'s scalar overload states.
inline void* descriptor_object(const fstring_view& v) {
    return const_cast<void*>(static_cast<const volatile void*>(
        static_cast<const void*>(&v)));
}

// The CHARACTER POINTER half of ``target_object`` (declared above, beside the
// scalar_ptr overload).  Defined here so ``fstring_view`` is complete.
template<typename T, std::enable_if_t<
             std::is_same_v<std::decay_t<T>, fstring_view>, int>>
inline void* target_object(const T& v) {
    return const_cast<void*>(static_cast<const volatile void*>(
        static_cast<const void*>(v.data())));
}
} // namespace f2c

// NULL() — F2018 16.9.141.  Declared here (ahead of f2c_arg below) because
// the sentinel's ONLY observable behaviour is the ABI pointer it crosses an
// argument list as; the overload that states it lives beside the other
// f2c_arg overloads for that reason.  See that overload's note.
namespace f2c {
// ``null_ptr_t`` / ``null_ptr()`` live in f2c_null.h so the pointer
// containers can be constructed from the sentinel without depending on this
// header's include order.

// A DISASSOCIATED pointer crosses an argument list as a NULL pointer: the
// sentinel denotes the ABSENCE of a descriptor, so there is no descriptor
// OBJECT to hand over by address and the address form cannot take it.  The
// callee's ``void*`` slot receives null, which is the ABI spelling of "this
// pointer is not associated" (gap_dg_pr21177 passes ``null(mold)`` to a
// POINTER dummy).
inline void* descriptor_object(null_ptr_t) { return nullptr; }
} // namespace f2c

// ═══════════════════════════════════════════════════════════════
//  f2c_arg — ABI-compatible void* argument helper
//  Pass scalar literals/expressions directly to void*-based ABI
//  functions without explicit temporaries.
//
//  Usage:
//    F2C_ABI_MODULE(mod, sub)(&arr, f2c_arg(5));
//
//  The temporary's lifetime is extended to the end of the full
//  expression, so the void* remains valid throughout the call.
//
//  For array views/temporaries that expose a data() pointer
//  (f2c::arr, slice_proxy, f2c_ptr_array, ...), the underlying
//  data buffer is passed instead of the view object's address —
//  matching Fortran pass-by-reference of the array-section storage.
//
//  A descriptor actual has TWO objects (the descriptor and what it
//  designates) and neither ``&x`` nor this helper alone states which one
//  the callee receives: that is the DUMMY's answer, spelled at the call
//  site by ``target_object`` / ``descriptor_object`` — see the block
//  above.
// ═══════════════════════════════════════════════════════════════

// Trait: type exposes a pointer-returning data() (array views/temporaries)
template<typename T, typename = void>
struct f2c_has_data_ptr : std::false_type {};
template<typename T>
struct f2c_has_data_ptr<T, std::void_t<decltype(std::declval<T&>().data())>>
    : std::is_pointer<decltype(std::declval<T&>().data())> {};

// Trait: type exposes a pointer-returning base() — the gfortran-layout array
// DESCRIPTOR (``fortran_array`` / ``f2c::array<T,N,f2c::abi>``) and its
// views.  It is the SECOND spelling of "this object's element storage":
// ``fortran_array`` deliberately does NOT mirror ``data()`` because the
// native layout already has a ``data`` FIELD (see fortran_descriptor.h),
// so a shape rule that only knows ``data()`` reads zero of its element
// storage.  Kept a distinct trait rather than folded into the one above
// because the two accessors need different call spellings.
template<typename T, typename = void>
struct f2c_has_base_ptr : std::false_type {};
template<typename T>
struct f2c_has_base_ptr<T, std::void_t<decltype(std::declval<T&>().base())>>
    : std::is_pointer<decltype(std::declval<T&>().base())> {};

// A C string (CHARACTER literal, or a `const char*` from a lowered
// CHARACTER expression) → the address of its CHARACTERS.
//
// The generic overload below returns `&val`, which for a `const char*` is
// the address of the POINTER VARIABLE.  A CHARACTER dummy is restored as
// `fstring<N>&` (or `fstring_view`), so the callee reads those bytes as
// character storage — it got the pointer's own byte pattern instead of the
// text.  Measured: `f2c_arg("U")` yielded a byte that is not 'U', so
// `lsame(uplo, "U")` returned FALSE inside DSYEV, which then reported
// `INFO = -2` ("argument 2, UPLO, is illegal") and returned garbage
// eigenvalues.  MYSTRAN's bar_01 surfaced it as `ERROR 1612: DSYEV CANNOT
// CONVERGE` in 540 benchmark cases — with the reference (native gfortran
// LAPACK) reporting none.
//
// Two overloads so an array still decays to its own storage: a string
// LITERAL arrives as `const char(&)[N]`, a `const char*` as itself.
template<typename T, std::enable_if_t<
             std::is_same_v<std::decay_t<T>, const char*> ||
             std::is_same_v<std::decay_t<T>, char*>, int> = 0>
inline void* f2c_arg(T&& val) {
    return const_cast<void*>(static_cast<const volatile void*>(val));
}
template<size_t N>
inline void* f2c_arg(const char (&val)[N]) {
    return const_cast<void*>(static_cast<const volatile void*>(val));
}

// Plain scalar values → address of that value.
//
// This is safe for BOTH an lvalue and a prvalue: a temporary bound to a
// reference parameter lives until the end of the full-expression, and the
// full-expression here is the CALL, so `&val` is valid for exactly as long
// as the callee may read it.  (Destruction happens after the call returns.)
//
// It is NOT safe to "fix" a suspected lifetime bug by copying into a
// runtime-side slot: a per-type slot is reused by the next prvalue in the
// same statement AND by any recursive re-entry, which silently changed
// FIB(15) from 610 to 26.  A test that appears to show a dangling prvalue
// here is showing something else (verify with a direct micro-repro first).
template<typename T, typename D = std::decay_t<T>,
         std::enable_if_t<!f2c_has_data_ptr<D>::value, int> = 0,
         std::enable_if_t<!std::is_same_v<D, const char*> &&
                          !std::is_same_v<D, char*>, int> = 0,
         std::enable_if_t<!f2c::is_abi_descriptor<D>::value, int> = 0>
inline void* f2c_arg(T&& val) {
    return const_cast<void*>(static_cast<const volatile void*>(&val));
}

// Array views/temporaries (arr, slice_proxy, ...) → address of their data().
template<typename T, typename D = std::decay_t<T>,
         std::enable_if_t<f2c_has_data_ptr<D>::value, int> = 0,
         std::enable_if_t<!f2c::is_abi_descriptor<D>::value, int> = 0>
inline void* f2c_arg(T&& val) {
    return const_cast<void*>(static_cast<const volatile void*>(val.data()));
}

// ABI descriptors (f2c::scalar_ptr, fortran_array, fortran_char) → the
// ADDRESS OF THE DESCRIPTOR ITSELF.
//
// They expose data() like an array view, so without this overload they would
// match the view case above and cross the ABI as their data FIELD — a bare
// element/character buffer where the callee expects the descriptor object.
// That is a wrong-value failure, not a compile error: the callee would read
// its first field out of the pointee's bytes.  The overload exists rather
// than relying on the plain-scalar one, which is gated on
// ``!f2c_has_data_ptr`` and therefore does not apply to them.
template<typename T, typename D = std::decay_t<T>,
         std::enable_if_t<f2c::is_abi_descriptor<D>::value, int> = 0>
inline void* f2c_arg(T&& val) {
    return const_cast<void*>(static_cast<const volatile void*>(&val));
}


// C_F_POINTER(CPTR, FPTR [, SHAPE]) — F2018 16.9.46, the inverse of C_LOC:
// associate the Fortran POINTER FPTR with the C address CPTR.
//
// FPTR is a POINTER OBJECT, so this is one of the few runtime entries that
// takes its argument by reference and MUTATES it — which is why the table
// routes the call through the "passthrough" argument strategy rather than
// handing over storage (see BUILTIN_ARG_STRATEGY in src/intrinsics.py).
//
// The association is deliberately NON-OWNING (``ptr_array::assign``): the
// storage belongs to the C side, so nothing here may free it — the same
// rule ``bind_to`` states for a Fortran pointer that designates a target it
// did not allocate.
//
// With SHAPE present the shape is the pointer array's extents, and the
// total element count is their product (the array is exactly SHAPE's
// elements laid out contiguously, which is what an object described by a C
// PTR to a block of storage is).  Without SHAPE the pointer is a scalar, so
// the association is one element.
namespace f2c {
template<typename T>
inline void c_f_pointer(void* cptr, ptr_array<T>& fptr, std::initializer_list<int> shape) {
    std::size_t n = 1;
    for (int d : shape) n *= static_cast<std::size_t>(d < 0 ? 0 : d);
    T* first = static_cast<T*>(cptr);
    fptr.assign(first, first + n);
}

template<typename T>
inline void c_f_pointer(void* cptr, ptr_array<T>& fptr) {
    T* first = static_cast<T*>(cptr);
    fptr.assign(first, first + 1);
}

// The SCALAR case: ``type(t), pointer :: img`` is a ``scalar_ptr<T>``
// (type_mapping), not a ``ptr_array``, so the same intrinsic needs the
// descriptor's form.  One element is the whole association — the SHAPE
// argument is illegal for a scalar FPTR (F2018 16.9.46 C_F_POINTER
// constraints), so there is no second overload to write.  A null CPTR
// disassociates FPTR, which is exactly ``operator=(T*)`` with a null.
template<typename T>
inline void c_f_pointer(void* cptr, scalar_ptr<T>& fptr) {
    fptr = static_cast<T*>(cptr);
}
} // namespace f2c


// ═══════════════════════════════════════════════════════════════
//  NULL() — the disassociated pointer (F2018 16.9.141)
//
//  The standard gives NULL()'s result no type of its own: it is a
//  disassociated pointer whose type and type parameters are supplied by
//  the context it appears in ("the pointer it is assigned to").  A
//  call site in generated code has no such context — the value is an
//  ACTUAL argument — so the runtime carries a TYPELESS sentinel and the
//  one place where NULL()'s meaning becomes observable is the ABI: as an
//  actual argument it IS the null pointer.
//
//  That single fact serves both shapes the corpus writes:
//
//    * an actual for an OPTIONAL dummy denotes an ABSENT argument, and
//      the runtime's own present_ is exactly `p != nullptr` — so the
//      absence is *defined* by this crossing, not merely observed here;
//    * an actual for a POINTER dummy denotes a disassociated pointer,
//      which the unified ABI spells the same way (the null descriptor
//      address — cf. the ``one(nullptr)`` an omitted OPTIONAL emits).
//
//  Without the overload below the generic f2c_arg would take the ADDRESS
//  of the temporary sentinel — a live, non-null pointer — which is the
//  one answer that is wrong for both shapes.
// ═══════════════════════════════════════════════════════════════

// The sentinel itself has no observable state, so it needs no members:
// every use of NULL() in generated code either crosses an argument list
// (the overload below) or is discarded.
inline void* f2c_arg(f2c::null_ptr_t) { return nullptr; }


// ═══════════════════════════════════════════════════════════════
//  ISO_C_BINDING C-pointer procedures — C_LOC / C_ASSOCIATED
//
//  The standard's C interoperability procedures (F2018 18.2.3) are
//  PROCEDURE entities of the intrinsic module ISO_C_BINDING, so a
//  converted unit reaches them through `USE, INTRINSIC ::` and never
//  through a definition it could lower against.  Their C++ form is here,
//  beside `f2c_arg`/`is_abi_descriptor`, because the question they answer
//  — which object the value DESIGNATES — is a C++ object-model question
//  the generated code cannot state itself.
//
//  ``type(c_ptr)`` is ``void*`` (type_mapping's C_PTR map), so both take
//  and return the raw C pointer the C callee sees.
// ═══════════════════════════════════════════════════════════════

namespace f2c {

// C_LOC(x) — the C address of X (F2018 18.2.3.8).
//
// The result is the address of the OBJECT X designates, which is not the
// same question as "which void* does this actual cross the ABI with"
// (``f2c_arg``): an owning container's address is the storage it holds,
// and a POINTER's is its target.  Three cases, in the order below:
//
//   1. a raw pointer — the pointer's own VALUE.  A Fortran POINTER/array
//      dummy whose C++ form is a raw pointer designates the pointee, not
//      the pointer variable, exactly as ``f2c::loc`` documents for the
//      Cray LOC intrinsic.
//   2. a type exposing its element storage as ``data()`` (the owning
//      f2c::arr / fortran_char / scalar_ptr family) or as ``base()`` (the
//      gfortran-layout array DESCRIPTOR, ``fortran_array``) — that storage.
//      This is what makes ``C_LOC`` of an allocatable CHARACTER the
//      character DATA (measured: gfortran's ``c_loc(s)`` and ``c_loc(s(1:1))``
//      compare associated) and ``C_LOC`` of an ARRAY the first element.
//   3. anything else — the object's own address.
//
// Case 1 is gated on ``is_pointer`` rather than left to overload
// resolution: the generic overloads decay an array argument to a pointer,
// so a T* parameter and a T&& parameter would both be viable for the same
// argument and the choice would rest on partial ordering.  Cases 2a/2b/3
// are disjoint on the traits, so exactly one is viable for any argument.
template<typename T>
inline void* c_loc(T* p) {
    return const_cast<void*>(static_cast<const volatile void*>(
        static_cast<const void*>(p)));
}
template<typename T, typename D = std::decay_t<T>,
         std::enable_if_t<f2c_has_data_ptr<D>::value, int> = 0>
inline void* c_loc(T&& val) {
    return const_cast<void*>(static_cast<const volatile void*>(val.data()));
}
template<typename T, typename D = std::decay_t<T>,
         std::enable_if_t<!f2c_has_data_ptr<D>::value
                          && f2c_has_base_ptr<D>::value
                          && !std::is_pointer_v<D>, int> = 0>
inline void* c_loc(T&& val) {
    return const_cast<void*>(static_cast<const volatile void*>(val.base()));
}
template<typename T, typename D = std::decay_t<T>,
         std::enable_if_t<!f2c_has_data_ptr<D>::value
                          && !f2c_has_base_ptr<D>::value
                          && !std::is_pointer_v<D>, int> = 0>
inline void* c_loc(T&& val) {
    return const_cast<void*>(static_cast<const volatile void*>(&val));
}

// C_FUNLOC(proc) — F2018 18.2.3.5: the C address of the procedure PROC.
// A procedure has no data storage, so this is the code address itself, the
// same opaque pointer the ABI stores for any procedure entity.  (C_LOC's
// overloads below are about DATA objects and must not be reached with a
// function: none of them would compile.)
template<typename R>
inline void* c_funloc(R* p) {
    return reinterpret_cast<void*>(p);
}

// C_ASSOCIATED(c[, t]) — association status of a C pointer (F2018 18.2.3.3).
//
// ``const void*`` overloads, deliberately NOT more overloads on
// ``f2c::associated``: that set types its Fortran-pointer answer off the
// ARGUMENT's shape (``associated(T* ptr, T& target)`` compares a pointer
// with the ADDRESS OF ITS TARGET), and a pair of ``C_PTR`` values would
// bind that template.  The C question — "is this the same address" — is
// not the Fortran one, so it gets its own name rather than a silently
// different answer from a shared one.
//
// The result is the file's default LOGICAL, so the width arrives as the
// template argument the mapping table spells (``f2c::c_associated
// <f2c_l{w}>`` — the same idiom SIZE/COUNT/MAXLOC use for their default
// INTEGER result).  Its overload of the constructor stores the canonical
// .TRUE. pattern for that width.
template<typename R = f2c_l4>
inline R c_associated(const void* c) {
    return R(c != nullptr);
}
template<typename R = f2c_l4>
inline R c_associated(const void* c, const void* t) {
    // A NULL C_PTR is associated with nothing — not even another NULL
    // (measured with gfortran: ``c_associated(c_null_ptr, c_null_ptr)`` is
    // FALSE), so the first operand's non-nullness is part of the answer
    // rather than redundant with the comparison.
    return R(c != nullptr && c == t);
}

} // namespace f2c


// ── Convenience macro for binding COMMON block variables ─────
// Usage:  F2C_COMMON(com), num, val;
// The macro returns a parenthesized temporary common_binder;
// each , var binds the variable via operator, chaining.
// Parentheses prevent C++ declaration parsing (most vexing parse).
// The block-base symbol is a global ABI symbol (extern "C" char foo_[N]),
// so it is referenced with explicit :: qualification: a local symbol may
// legally shadow it (e.g. COMMON /SYSTEM/ SYSTEM — the member SYSTEM is
// escaped to system_ by safe_ident, colliding with the block base
// system_).  Name lookup without :: would bind the local symbol instead
// of the block base → common_binder(common_ref&) does not compile.
#define F2C_COMMON(block) (f2c::common_binder(::block##_))

// ── List-directed output format macros (override with -D at compile time) ──
// Match gfortran defaults: INTEGER→I12, REAL→F13.8, DOUBLE→1PE24.15E2
// Leading space matches Fortran list-directed spacing conventions.
// The integer field follows the INTEGER's OWN width, which is static since
// the generator emits an explicit f2c_i4/f2c_i8: a 4-byte INTEGER gets I12,
// an 8-byte one gets I20.  Write sites therefore branch on the TYPE rather
// than on a build-time default-kind macro.
#ifndef F2C_FMT_I4
  #define F2C_FMT_I4      " %11d"       // 12-char field: separator + I11
#endif
#ifndef F2C_FMT_I8
  #define F2C_FMT_I8      " %20lld"     // I20 (gfortran INTEGER*8)
#endif
#ifndef F2C_FMT_REAL
  #define F2C_FMT_REAL    " %#.9g"      // list-directed: high precision
#endif
#ifndef F2C_FMT_DOUBLE
  #define F2C_FMT_DOUBLE  " %#.17g"     // list-directed: full double precision
#endif

// ── Runtime includes ──
#include "array.h"
// After fortran_descriptor.h (above), which pulls in array_v2.h: the
// dispatch needs arr / farrs / farrs_view / fortran_array in scope.
#include "array_dispatch.h"
#include "array_intrinsics.h"
// After array_dispatch.h, which makes arr / farrs / fortran_array and the
// to_arr() trait (``_has_to_arr``) visible: the whole-array part reference
// view is written against both.
#include "part_ref.h"
#include "unit_manager.h"
#include "fortran_string.h"   // before write.h: write_list needs fstring<N>
// The polymorphic descriptors are declared after fortran_string.h and
// array.h because their array form is written against ``fstrs_view`` /
// ``arr<T,N>`` (the typed views a SELECT TYPE branch binds).
#include "f2c_class_desc.h"
#include "write.h"
#include "io.h"
#include "common_manager.h"
#include "namelist.h"
#include "stop.h"

namespace f2c {

// A FINITE polymorphic (``class(t)``) entity's designated object — the same
// question ``target_object`` answers for a ``scalar_ptr``, and the same
// answer: a dummy that is not itself a descriptor associates with the
// TARGET, so the descriptor hands over word 0.  Defined here because
// ``class_desc`` is complete only after f2c_class_desc.h.
template<typename T>
inline void* target_object(const class_desc<T>& p) {
    return const_cast<void*>(static_cast<const volatile void*>(
        static_cast<const void*>(p.data)));
}


// Out-of-line definition of the assignment fstring declares (see
// fortran_string.h): a CHARACTER member of a COMMON block — bound as
// ``common_ref<fstring<M>>`` — assigned into a differently sized CHARACTER
// target.  Fortran truncates/pads, which is exactly what the different-sized
// fstring assignment does, so unwrap the COMMON wrapper and delegate.
// Defined here because common_ref is complete only after fortran_string.h.
template<size_t N>
template<size_t M>
inline fstring<N>& fstring<N>::operator=(const common_ref<fstring<M>>& other) {
    return *this = static_cast<const fstring<M>&>(other);
}

// ── Hollerith constant: interpret N bytes as a bit pattern stored in f2c_r4 ──
inline f2c_r4 hollerith_to_real(const char* bytes, size_t count) {
    f2c_r4 result = f2c_r4{0};
    size_t n = (count > sizeof(f2c_r4)) ? sizeof(f2c_r4) : count;
    std::memcpy(&result, bytes, n);
    return result;
}

// ── TRANSFER intrinsic (bit-level copy) ───────────────────────

// The BYTES a TRANSFER source carries (F2018 16.9.209: "the bits of the
// SOURCE").  A CHARACTER source's value IS its characters — its C++ object
// also holds the pointer and the length, so copying ``sizeof`` transferred
// those FIELDS and the result read back a heap address (measured:
// gap_dg_transfer_intrinsic_2's ``transfer(string, "xy", len(string))``).
// An ARRAY source is the same story one level down: what travels is its
// elements' data, never the container's own fields.  Stated generically for
// every array representation (``arr``, ``farrs``, ``ptr_array``, the bracket
// SECTION proxy) — a representation-specific overload below overrides it
// where its element count is not ``capacity()``.
//
// A STRIDED section proxy exposes ``data()`` at its FIRST element only, so
// it must be materialized before it reaches here; the lowering emits
// ``.to_arr()`` for a stepped section (F2018 9.5.3.2 makes a section an
// array VALUE, so that materialization is the semantic one).
template<typename T>
inline const void* _transfer_src_bytes(const T& src, std::size_t& n) {
    if constexpr (is_fstring_like_v<std::decay_t<T>>) {
        n = src.size();
        return src.data();
    } else if constexpr (is_element_typed_array<T>::value) {
        n = static_cast<std::size_t>(src.capacity())
            * sizeof(typename std::decay_t<T>::value_type);
        return src.data();
    } else {
        n = sizeof(T);
        return &src;
    }
}

template<typename V, int K>
inline const void* _transfer_src_bytes(const arr<V, K>& src, std::size_t& n) {
    n = static_cast<std::size_t>(src.capacity()) * sizeof(V);
    return src.data();
}

// The ABI DESCRIPTOR form (an assumed-shape dummy's array).  It states its
// element span separately from ``sizeof(T)`` — a CHARACTER array's is the
// hidden length argument — so the byte count is ``size() * elem_len_bytes()``.
template<typename V, int K>
inline const void* _transfer_src_bytes(const fortran_array<V, K>& src,
                                       std::size_t& n) {
    n = static_cast<std::size_t>(src.size())
        * static_cast<std::size_t>(src.elem_len_bytes());
    return src.base();
}

// A concatenation / TRIM result — the runtime spells those as std::string
// (``f2c::trim(s1) // '  JK'``), and its VALUE is its characters, not the
// three pointers and a size the class object is made of.  Without this the
// generic form transferred the container's fields and the result read back a
// heap address (measured: gfortran.dg/transfer_array_intrinsic_4.f90's
// ``TRANSFER(trim(s1)//'       JK', (/0_1/))``).
inline const void* _transfer_src_bytes(const std::string& src,
                                       std::size_t& n) {
    n = src.size();
    return src.data();
}

// An ASSUMED-LENGTH CHARACTER ARRAY (``character(*) :: a(:)``): its bytes are
// ``count()`` elements of ``size()`` characters each.  ``capacity()`` on this
// view is the ELEMENT length (the hidden ABI length argument), so the
// generic array rule above would count one element's worth for the whole
// array (measured: gap_dg_transfer_array_intrinsic_2's ``transfer(ch1, ic)``
// on ``character(*) :: ch1(2)``).
inline const void* _transfer_src_bytes(const fstrs_view& src,
                                       std::size_t& n) {
    n = static_cast<std::size_t>(src.count()) * src.size();
    return src.data();
}

// The deferred-length CHARACTER ABI descriptor: same reason — its value is
// the characters it designates.
inline const void* _transfer_src_bytes(const fortran_char& src,
                                       std::size_t& n) {
    n = src.size();
    return src.data();
}

// A CHARACTER LITERAL, written as an array of N bytes with a terminating
// NUL: the value is N-1 characters.  The bracket form is a better match than
// the generic ``const T&``, so it is selected without any trait.
template<std::size_t N>
inline const void* _transfer_src_bytes(const char (&src)[N], std::size_t& n) {
    n = N - 1;
    return src;
}


// Specialization: copy bits into fstring (CHARACTER result)
template<typename T, size_t N>
inline fstring<N> transfer(const T& src, const fstring<N>& /*mold*/) {
    std::size_t src_bytes = 0;
    const void* p = _transfer_src_bytes(src, src_bytes);
    fstring<N> result;
    const std::size_t copy_n = src_bytes < N ? src_bytes : N;
    if (copy_n) std::memcpy(result.data(), p, copy_n);
    return result;
}

// An ARRAY VALUE (an implied-DO / constructor generator) whose elements are
// CHARACTER values, transferred into a CHARACTER mold.
//
// F2018 16.9.203: TRANSFER's result has MOLD's type and the source's bit
// sequence.  A generator is not an object, so the generic overload above
// would copy the generator's own representation (a callable plus bounds) —
// the elements were never read.  Each element is a CHARACTER value of its own
// declared width, so the byte sequence they denote is their concatenation,
// which is what ``_concat_operand`` states for every string representation
// and for a bare one-character value.  The overload is constrained to those
// element types, so a NUMERIC generator still takes the generic (bit) form.
template<typename Func, size_t N,
         typename V = typename implied_do<Func>::value_type,
         std::enable_if_t<_is_substr_proxy_v<V> || _is_strish_v<V>
                          || std::is_same_v<std::decay_t<V>, char>, int> = 0>
inline fstring<N> transfer(const implied_do<Func>& src, const fstring<N>&) {
    std::string bytes;
    src.for_each([&](auto&& v) { bytes += _concat_operand(v); });
    fstring<N> result;
    size_t copy_n = bytes.size() < N ? bytes.size() : N;
    if (copy_n) std::memcpy(result.data(), bytes.data(), copy_n);
    return result;
}

// The same specialization for a mold whose CHARACTER length is a RUNTIME
// value (an assumed-length ``character(*)`` dummy, a deferred-length one, or
// a concatenation result).  The result is a CHARACTER value of the MOLD's
// length (F2018 16.9.209), so the length is read from the mold and the bytes
// are zero-filled past the source's end — exactly what the fixed-length form
// does with its N.
template<typename T>
inline fstring_dyn transfer(const T& src, const fstring_view& mold) {
    const std::size_t n = mold.size();
    std::size_t src_bytes = 0;
    const void* p = _transfer_src_bytes(src, src_bytes);
    fstring_dyn result(n);
    if (n) std::memset(result.data(), 0, n);
    const std::size_t copy_n = src_bytes < n ? src_bytes : n;
    if (copy_n) std::memcpy(result.data(), p, copy_n);
    return result;
}

template<typename T>
inline fstring_dyn transfer(const T& src, const fstring_dyn& mold) {
    return transfer(src, fstring_view(mold.data(), mold.size()));
}

// MOLD is an ARRAY (F2018 16.9.209): with no SIZE the result is a rank-one
// array of the MOLD's ELEMENT type, long enough to hold SOURCE's bits.  The
// mold contributes its element TYPE and rank only — never its own extent,
// which is why a disassociated POINTER-array mold still yields one element
// for a one-element source.  Without this overload the call fell to the
// scalar form with U = the CONTAINER, and the result was a copy of the mold
// itself (measured: gap_dg_transfer_simplify_5's ``size(transfer(1, t%i))``
// answered the mold's own size, 0, instead of 1).
//
// A CHARACTER value is array-LIKE (``data()``/``capacity()``) but is a
// scalar mold, so it is excluded — the same exclusion ``is_array_like``'s
// readers all need.
template<typename T, typename U,
         typename std::enable_if_t<is_array_like<std::decay_t<U>>::value
                                   && !is_fstring_like_v<std::decay_t<U>>,
                                   int> = 0>
inline arr<typename std::decay_t<U>::value_type, 1>
transfer(const T& src, const U& /*mold*/) {
    using E = typename std::decay_t<U>::value_type;
    std::size_t src_bytes = 0;
    const void* p = _transfer_src_bytes(src, src_bytes);
    const int n = static_cast<int>((src_bytes + sizeof(E) - 1) / sizeof(E));
    arr<E, 1> r(std::array<int, 1>{n > 0 ? n : 1});
    if (n <= 0) { r.clear(); return r; }
    std::memset(r.data(), 0, static_cast<std::size_t>(n) * sizeof(E));
    const std::size_t dst_bytes = static_cast<std::size_t>(n) * sizeof(E);
    std::memcpy(r.data(), p, src_bytes < dst_bytes ? src_bytes : dst_bytes);
    return r;
}

// General: bit-level copy between POD types
template<typename T, typename U,
         typename std::enable_if_t<!is_array_like<std::decay_t<U>>::value
                                   || is_fstring_like_v<std::decay_t<U>>,
                                   int> = 0>
inline U transfer(const T& src, const U& /*mold*/) {
    // VALUE-INITIALIZED, not ``U{0}``: a CHARACTER-typed result (``fstring``)
    // has both a char and a ``const char*`` constructor, so the literal 0
    // makes the braced init AMBIGUOUS — and a container mould (``farrs``)
    // takes no such initializer at all.  ``U{}`` is the same zeroed value for
    // a POD and the only form that names no constructor argument, so one
    // spelling serves both.
    std::size_t src_bytes = 0;
    const void* p = _transfer_src_bytes(src, src_bytes);
    U result{};
    const std::size_t copy_n =
        src_bytes < sizeof(U) ? src_bytes : sizeof(U);
    if (copy_n) std::memcpy(&result, p, copy_n);
    return result;
}

// ── TRANSFER with an explicit RESULT SIZE (F2018 16.9.209) ─────
// ``TRANSFER(SOURCE, MOLD, SIZE)`` is the rank-one array of SIZE elements of
// MOLD's type whose bits are SOURCE's, zero-filled past SOURCE's end (the
// standard leaves those bits undefined; a zero is the deterministic reading
// and is what the element buffer starts as).  Without this overload the
// three-argument form — how a portable ``transfer(s, "x", len(s))`` is
// written — had no candidate at all (measured: gap_dg_achar_4).
template<typename T, typename U, typename S,
         typename std::enable_if_t<std::is_integral_v<S>, int> = 0>
inline arr<U, 1> transfer(const T& src, const U& /*mold*/, S size) {
    const int n = static_cast<int>(size);
    arr<U, 1> r(std::array<int, 1>{n > 0 ? n : 1});
    if (n <= 0) { r.clear(); return r; }
    std::memset(r.data(), 0, static_cast<std::size_t>(n) * sizeof(U));
    std::size_t src_bytes = 0;
    const void* p = _transfer_src_bytes(src, src_bytes);
    const std::size_t dst_bytes = static_cast<std::size_t>(n) * sizeof(U);
    std::memcpy(r.data(), p, src_bytes < dst_bytes ? src_bytes : dst_bytes);
    return r;
}

// The same form with a CHARACTER LITERAL as MOLD (``transfer(s, "x", n)``):
// the literal's C++ type is an ARRAY of char, but Fortran's MOLD there is
// CHARACTER(LEN=M-1) — a CHARACTER type, so the result's element type is
// that CHARACTER, i.e. ``fstring<M-1>``, never a bare ``char``.  Returning
// ``arr<char,1>`` produced a value the typed lowering could not consume
// ("conversion from 'arr<char>' to 'arr<f2c::fstring<1>>'"; measured:
// gap_dg_achar_4's ``transfer(string, "x", len(string))`` and
// gap_dg_pr83864's ``transfer('abc','z',3)``).
//
// The element bytes ARE contiguous (``fstring<N>``'s only member is its
// ``char[N]`` buffer), so the copy is one memcpy over the element storage,
// exactly as the character-less overloads below do it.
template<typename T, std::size_t M, typename S,
         typename std::enable_if_t<std::is_integral_v<S>, int> = 0>
inline arr<fstring<(M > 0 ? M - 1 : 0)>, 1>
transfer(const T& src, const char (& /*mold*/)[M], S size) {
    using E = fstring<(M > 0 ? M - 1 : 0)>;
    const int n = static_cast<int>(size);
    arr<E, 1> r(std::array<int, 1>{n > 0 ? n : 1});
    if (n <= 0) { r.clear(); return r; }
    std::memset(r.data(), 0, static_cast<std::size_t>(n) * sizeof(E));
    std::size_t src_bytes = 0;
    const void* p = _transfer_src_bytes(src, src_bytes);
    const std::size_t dst_bytes = static_cast<std::size_t>(n) * sizeof(E);
    std::memcpy(reinterpret_cast<void*>(r.data()), p,
                src_bytes < dst_bytes ? src_bytes : dst_bytes);
    return r;
}

// MOLD written as an ARRAY CONSTRUCTOR — ``transfer(src, (/0d0/), n)``.  The
// standard reads MOLD's TYPE, never its value (F2018 16.9.209), and the
// result of a SIZE-bearing TRANSFER is a rank-one array of that type, so the
// mold's ELEMENT type is what the call means.  Without this overload the
// container itself was deduced as ``U`` and the function tried to return an
// ``arr<arr<double,1>,1>`` (measured: gap_dg_pr32136).
template<typename T, typename U, int M, typename S,
         typename std::enable_if_t<std::is_integral_v<S>, int> = 0>
inline arr<U, 1> transfer(const T& src, const arr<U, M>& /*mold*/, S size) {
    return transfer<T, U, S>(src, U{}, size);
}

// The SOURCE of a TRANSFER may itself be an array VALUE (``transfer([.true.],
// [0d0], 1)``) — the standard copies the BITS of the source's elements, so
// what travels is the array's DATA, never its descriptor.  Copying ``&src``
// transferred the container's own fields (a heap pointer) and the caller then
// read whatever it pointed at (measured: SIGSEGV, gap_dg_pr32136).
template<typename U, int M, typename V, int K, typename S,
         typename std::enable_if_t<std::is_integral_v<S>, int> = 0>
inline arr<U, 1> transfer(const arr<V, K>& src, const arr<U, M>& mold, S size) {
    const int n = static_cast<int>(size);
    arr<U, 1> r(std::array<int, 1>{n > 0 ? n : 1});
    if (n <= 0) { r.clear(); return r; }
    std::memset(r.data(), 0, static_cast<std::size_t>(n) * sizeof(U));
    const std::size_t src_bytes =
        static_cast<std::size_t>(src.capacity()) * sizeof(V);
    const std::size_t dst_bytes = static_cast<std::size_t>(n) * sizeof(U);
    std::memcpy(r.data(), src.data(), src_bytes < dst_bytes ? src_bytes
                                                            : dst_bytes);
    return r;
}
// MOLD written as a CHARACTER SECTION (``transfer(i, str(1:4))``).  The mold
// is a CHARACTER whose LEN is ``size()`` — a RUN-TIME value — so the result
// is the runtime's dynamic-width string; the general ``transfer(const T&,
// const U&)`` instead deduced the PROXY type and tried to default-construct
// it, which no proxy is (measured: gap_dg_transfer_check_2's "no matching
// function for substr_proxy(<brace-enclosed initializer list>)").  Bytes past
// SOURCE are zero-filled, the same deterministic reading the other overloads
// take for the bits the standard leaves undefined.
template<typename T, typename S>
inline std::string transfer(const T& src, const substr_proxy<S>& mold) {
    std::string r(mold.size(), '\0');
    const std::size_t copy_n =
        sizeof(T) < r.size() ? sizeof(T) : r.size();
    if (copy_n) std::memcpy(&r[0], &src, copy_n);
    return r;
}

// The same mold with an explicit SIZE: a rank-one CHARACTER array of SIZE
// elements, exactly what the CHARACTER-LITERAL mold overload produces.
template<typename T, typename S, typename N,
         typename std::enable_if_t<std::is_integral_v<N>, int> = 0>
inline arr<char, 1> transfer(const T& src, const substr_proxy<S>& /*mold*/,
                             N size) {
    return transfer<T, char, N>(src, char{}, size);
}

// MOLD that is a POINTER ARRAY: the result is the rank-one array of the
// mould ELEMENT that holds SOURCE's bits (F2018 16.9.209 — "MOLD ...
// determines the type and type parameters of the result").  Without this
// the whole-object overload matched, returned a value of the CONTAINER's
// own type — an empty one — and SIZE answered 0 where gfortran answers 1
// (measured: gap_dg_transfer_simplify_5's ``size(transfer(1, t%i))`` on an
// unallocated POINTER array).
//
// Spelled for the container rather than for "any array-like mould"
// because the whole-object overload takes a bare ``const U&``: a second
// unconstrained template with the same parameter list is AMBIGUOUS with it
// (partial ordering cannot separate them), and excluding the array-like set
// from that overload instead turned three working scalar-mould cases into
// build failures.
template<typename T, typename U>
inline arr<U, 1> transfer(const T& src, const ptr_array<U>& /*mold*/) {
    std::size_t src_bytes = 0;
    (void)_transfer_src_bytes(src, src_bytes);
    const int n = static_cast<int>((src_bytes + sizeof(U) - 1) / sizeof(U));
    return transfer<T, U, int>(src, U{}, n > 0 ? n : 1);
}

// MOLD's TYPE, NO SIZE: F2018 16.9.209 makes the result the smallest
// rank-one array that can hold SOURCE's bits — ``transfer(1d0, [.true.])``
// has TWO elements (8 bytes of SOURCE in 4-byte elements), not MOLD's own
// extent of one.  Taking MOLD's capacity truncated SOURCE to the mold's size,
// so a round trip through a narrower mold lost the upper bits (measured:
// gap_dg_pr32136's ``transfer(transfer(sqrt(2d0), [.true.]), [0d0], 1)``
// returned 8.5e-315 instead of sqrt(2)).
template<typename T, typename U, int M>
inline arr<U, 1> transfer(const T& src, const arr<U, M>& /*mold*/) {
    const std::size_t bytes = sizeof(T);
    const int n = static_cast<int>((bytes + sizeof(U) - 1) / sizeof(U));
    return transfer<T, U, int>(src, U{}, n);
}

// The NO-SIZE form with an ARRAY SOURCE: the bytes that travel are the
// source's ELEMENT DATA, so the count is its capacity times its element size.
// Without this the general scalar overload above would take ``sizeof(arr)``
// — the container's own fields — and read a heap pointer as data.
template<typename V, int K, typename U, int M>
inline arr<U, 1> transfer(const arr<V, K>& src, const arr<U, M>& /*mold*/) {
    const std::size_t src_bytes =
        static_cast<std::size_t>(src.capacity()) * sizeof(V);
    const int n = static_cast<int>((src_bytes + sizeof(U) - 1) / sizeof(U));
    arr<U, 1> r(std::array<int, 1>{n > 0 ? n : 1});
    if (n <= 0) { r.clear(); return r; }
    std::memset(r.data(), 0, static_cast<std::size_t>(n) * sizeof(U));
    const std::size_t dst_bytes = static_cast<std::size_t>(n) * sizeof(U);
    std::memcpy(r.data(), src.data(), src_bytes < dst_bytes ? src_bytes
                                                            : dst_bytes);
    return r;
}

// The same form with a CHARACTER LITERAL as MOLD and NO SIZE
// (``transfer(i, "wxyz")``): the mold's Fortran type is CHARACTER(4), so the
// result is that many characters holding the source's bits (F2018 16.9.209).
// The general ``transfer(const T&, const U&)`` cannot serve an array mold —
// it would have to RETURN the array type — so the literal spelling has its
// own overload (measured: gap_dg_equiv_7's big-endian probe).
template<typename T, std::size_t M>
inline fstring<M - 1> transfer(const T& src, const char (& /*mold*/)[M]) {
    constexpr std::size_t N = M - 1;
    fstring<N> result;
    const std::size_t copy_n = sizeof(T) < N ? sizeof(T) : N;
    std::memcpy(result.data(), &src, copy_n);
    return result;
}

// The same literal mold with an ARRAY SOURCE (``transfer(a, "xy")``).  The
// bits that travel are the elements' DATA, not the container object: copying
// ``sizeof(arr)`` transferred the container's own fields — a heap pointer —
// and the caller read whatever it pointed at (measured:
// gap_dg_transfer_intrinsic_2's ``transfer(merge(...), "xy")`` came back as
// garbage instead of the source's first two characters).
template<typename V, int K, std::size_t M>
inline fstring<M - 1> transfer(const arr<V, K>& src,
                               const char (& /*mold*/)[M]) {
    constexpr std::size_t N = M - 1;
    fstring<N> result;
    const std::size_t src_bytes =
        static_cast<std::size_t>(src.capacity()) * sizeof(V);
    const std::size_t copy_n = src_bytes < N ? src_bytes : N;
    std::memcpy(result.data(), src.data(), copy_n);
    return result;
}

// The same array source with a fixed-width fstring mold.
//
// The bytes that travel are the ELEMENTS' DATA (F2018 16.9.203: the bits of
// the SOURCE).  For a CHARACTER element that is the characters it denotes,
// concatenated — never the C++ objects that hold them: a runtime-width
// string carries its own pointer and length, so ``capacity() * sizeof(V)``
// copied those fields and the result read back garbage (measured:
// gap_dg_pr89077's ``transfer([(s(i:i), i=1,len(s))], s)``).  A fixed-width
// element's raw bytes already ARE its characters, so the two branches agree
// there; the split exists for the runtime-width one.
template<typename V, int K, std::size_t N>
inline fstring<N> transfer(const arr<V, K>& src, const fstring<N>& /*mold*/) {
    fstring<N> result;
    if constexpr (is_fstring_like_v<V>) {
        std::size_t pos = 0;
        const int n = src.capacity();
        for (int i = 0; i < n && pos < N; ++i) {
            const V& e = src.data()[i];
            const std::size_t take =
                e.size() < N - pos ? e.size() : N - pos;
            if (take) std::memcpy(result.data() + pos, e.data(), take);
            pos += take;
        }
        return result;
    }
    const std::size_t src_bytes =
        static_cast<std::size_t>(src.capacity()) * sizeof(V);
    const std::size_t copy_n = src_bytes < N ? src_bytes : N;
    std::memcpy(result.data(), src.data(), copy_n);
    return result;
}

// The same array source with a RUNTIME-LENGTH CHARACTER mold — a
// ``std::string`` value (REPEAT/TRIM results, a deferred-length string).
// The result has the MOLD's type and length (F2018 16.9.109), so the bytes
// that travel are the elements' DATA, cut or blank-padded to that length.
// Without this overload the generic bit copy took the CONTAINER for the
// source: the std::string it produced held the array's first characters in
// its own data pointer, and the copy-out segfaulted (measured:
// gap_dg_achar_4's ``transfer(merge(...), repeat("x", len(s)))``).
template<typename V, int K>
inline std::string transfer(const arr<V, K>& src, const std::string& mold) {
    const std::size_t n = mold.size();
    std::string result(n, ' ');
    const std::size_t src_bytes =
        static_cast<std::size_t>(src.capacity()) * sizeof(V);
    const std::size_t copy_n = src_bytes < n ? src_bytes : n;
    if (copy_n) std::memcpy(&result[0], src.data(), copy_n);
    return result;
}

// ── common_ref forwarding for INDEX ───────────────────────────
// Template argument deduction does not consider user-defined implicit
// conversions, so INDEX on a COMMON-block CHARACTER (a
// common_ref<fstring<N>>) cannot match the fstring<N> overloads in
// fortran_string.h.  Unwrap common_ref arguments and re-dispatch —
// the same pattern as the pow_int forwarding at the top of this file.
template<typename R = f2c_i4, size_t N, typename Sub>
inline R index(common_ref<fstring<N>> s, const Sub& sub, bool back = false) {
    using U = typename detail::unwrap_common_ref<std::decay_t<const Sub&>>::type;
    const U unwrapped = static_cast<U>(sub);
    return f2c::index<R>(static_cast<const fstring<N>&>(s), unwrapped, back);
}

// Symmetric: INDEX(fstring<N>, common_ref<fstring<M>>).
template<typename R = f2c_i4, size_t N, size_t M>
inline R index(const fstring<N>& s, common_ref<fstring<M>> sub, bool back = false) {
    return f2c::index<R>(s, static_cast<const fstring<M>&>(sub), back);
}

// ── common_ref forwarding for TRIM ────────────────────────────
// Same reason as INDEX above: deduction cannot see through common_ref's
// conversion operator, so `trim` on a COMMON-block CHARACTER — which
// generated code writes constantly (`trim(rfdircty)`) — finds no overload.
// Named by the ELEMENT type rather than a bare `T` so it stays unambiguous
// beside the `fstring<N>` overload in fortran_string.h.
template<size_t N>
inline std::string trim(common_ref<fstring<N>> s) {
    return f2c::trim(static_cast<const fstring<N>&>(s));
}

// ── common_ref forwarding for CHARACTER concatenation ─────────
// Fortran `//` maps to `+`, and `fstring<N>` carries a whole operator+
// family (char / const char* / std::string / fstring, both sides) that
// `common_ref<fstring<N>>` has none of.  Ordinary corpus code concatenates a
// COMMON CHARACTER: NASTRAN-95's nastplot.f has `COMMON /EC/ ESC,CLEAR` with
//
//     CLEAR = ESC//CHAR(12)      -> common_ref<fstring<1>> + char
//     LINCLR = ESC//'ML1'        -> common_ref<fstring<1>> + std::string
//
// and neither matches, for the deduction reason recorded on `pow_int` above
// and on `trim` below it.
//
// SFINAE-constrained exactly like the `==`/`!=` forwarders below: the
// non-wrapped operand must not itself be a common_ref, so two wrapped values
// still concatenate through `operator T&()` and a numeric `common_ref + int`
// is left to the built-in operators.  The return type is deduced from the
// real expression rather than repeated, so each of fstring's overloads is
// reached on its own terms.
template<size_t N, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value>>
inline auto operator+(const common_ref<fstring<N>>& a, const U& b)
    -> decltype(static_cast<const fstring<N>&>(a) + b) {
    return static_cast<const fstring<N>&>(a) + b;
}
template<size_t N, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value>>
inline auto operator+(const U& a, const common_ref<fstring<N>>& b)
    -> decltype(a + static_cast<const fstring<N>&>(b)) {
    return a + static_cast<const fstring<N>&>(b);
}

// ── common_ref forwarding for the remaining CHARACTER intrinsics ──────
// INDEX, TRIM and `//` have forwarders just above, LEN_TRIM has a generic
// one in fortran_string.h, and the bit intrinsics have a complete block
// further down this file.  The REST of the character intrinsics had none,
// because the shape was discovered one reported corpus failure at a time:
// LEN was patched three times by adding one more *shape* (the
// character-array overloads, the default-integer return kind, the farrs
// spelling) rather than one more *intrinsic*.  A COMMON-block CHARACTER is
// `common_ref<fstring<N>>`, deduction cannot see through its conversion
// operator, and so `LEN`, `ICHAR`, `ADJUSTL` and `ADJUSTR` all failed on it
// with "no matching function".
//
// Enumerated as one set — every intrinsic in FORTRAN_INTRINSIC_TO_C whose
// argument is CHARACTER — so the next one found is a missing entry here,
// not a fifth patch to LEN.  LNBLNK is the one deliberate omission: ifort
// rejects it ("This name does not have a type"), so no fixture that must
// build under both compilers can exercise it, and a forwarder no fixture
// can reach would be speculative.
template<typename R = f2c_i4, typename T>
inline R len(const common_ref<T>& s) {
    return f2c::len<R>(static_cast<const T&>(s));
}
template<typename R = f2c_i4, typename T>
inline R ichar(const common_ref<T>& s) {
    return f2c::ichar<R>(static_cast<const T&>(s));
}
// Named by the result type rather than by the argument, because the wrapped
// CHARACTER must come back as the same fstring<N> adjustl/adjstr return.
template<size_t N>
inline fstring<N> adjustl(const common_ref<fstring<N>>& s) {
    return f2c::adjustl(static_cast<const fstring<N>&>(s));
}
template<size_t N>
inline fstring<N> adjstr(const common_ref<fstring<N>>& s) {
    return f2c::adjstr(static_cast<const fstring<N>&>(s));
}

} // namespace f2c

// ── Undefine C macros that conflict with common Fortran variable names ──
// <cerrno> defines errno as a macro (e.g. (*__errno_location())), which
// prevents using "errno" as a Fortran variable name in generated code.
#ifdef errno
#undef errno
#endif

namespace f2c {
// The bit intrinsics have the same deduction problem: a COMMON member is a
// common_ref<T>, and `ishft(common_ref<int>&, int)` cannot deduce T for
// `ishft(T, S)`.  Unwrap and re-dispatch, mirroring pow_int above.
template<typename T, typename S>
inline auto ishft(common_ref<T> i, S shift) {
    return f2c::ishft(static_cast<T>(i), shift);
}
template<typename T> inline auto bit_not(common_ref<T> a) {
    return f2c::bit_not(static_cast<T>(a));
}
template<typename T, typename U> inline auto bit_and(common_ref<T> a, U b) {
    return f2c::bit_and(static_cast<T>(a), b);
}
template<typename T, typename U> inline auto bit_or(common_ref<T> a, U b) {
    return f2c::bit_or(static_cast<T>(a), b);
}
template<typename T, typename U> inline auto bit_xor(common_ref<T> a, U b) {
    return f2c::bit_xor(static_cast<T>(a), b);
}
template<typename T, typename S> inline auto ibclr(common_ref<T> i, S pos) {
    return f2c::ibclr(static_cast<T>(i), pos);
}
template<typename T, typename S> inline auto ibset(common_ref<T> i, S pos) {
    return f2c::ibset(static_cast<T>(i), pos);
}
template<typename T, typename S> inline auto btest(common_ref<T> i, S pos) {
    return f2c::btest(static_cast<T>(i), pos);
}
template<typename T, typename U> inline auto bit_iand(common_ref<T> a, U b) {
    return f2c::bit_iand(static_cast<T>(a), b);
}
template<typename T, typename U> inline auto bit_ior(common_ref<T> a, U b) {
    return f2c::bit_ior(static_cast<T>(a), b);
}
template<typename T, typename U> inline auto bit_ieor(common_ref<T> a, U b) {
    return f2c::bit_ieor(static_cast<T>(a), b);
}
} // namespace f2c
