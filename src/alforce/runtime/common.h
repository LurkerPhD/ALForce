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

// ── Zero-width member attribute ──
// Marks a data member that must occupy no storage bytes — an empty class
// subobject that would otherwise claim one byte and shift every later member.
// [[no_unique_address]] is the standard spelling; GCC and Clang accept it in
// C++17 mode (alforce's standard), with the GNU attribute as the fallback
// where the feature macro is unavailable.
#if defined(__has_cpp_attribute)
  #if __has_cpp_attribute(no_unique_address)
    #define F2C_NO_UNIQUE_ADDRESS [[no_unique_address]]
  #endif
#endif
#ifndef F2C_NO_UNIQUE_ADDRESS
  #if defined(__GNUC__) || defined(__clang__)
    #define F2C_NO_UNIQUE_ADDRESS __attribute__((__no_unique_address__))
  #else
    #define F2C_NO_UNIQUE_ADDRESS
  #endif
#endif

// Strict-aliasing escape hatch for Fortran storage-associated aggregates
// (SEQUENCE derived types shared across scoping units, polymorphic class_desc
// views cast across base/derived).  Applied strictly locally — never on
// ordinary compute structs or Rank>=1 numeric descriptors.
#ifndef F2C_MAY_ALIAS
  #if defined(__GNUC__) || defined(__clang__)
    #define F2C_MAY_ALIAS __attribute__((__may_alias__))
  #else
    #define F2C_MAY_ALIAS
  #endif
#endif

namespace f2c {
namespace detail {
// Unfortified raw byte-transfer helpers for Fortran COMMON / EQUIVALENCE /
// assumed-size / open-core storage.  In legacy F77 (e.g. NASTRAN-95's
// COMMON /ZZZZZZ/), a subroutine TU legitimately declares a smaller COMMON
// prefix (e.g. char zzzzzz_[2800000] or CORE(1)) than the linker-merged
// block (56 MB) and indexes beyond its local TU extent.  Under glibc
// _FORTIFY_SOURCE>=2 (Ubuntu GCC -O2 default), std::memcpy/memmove/memset
// and std::fread expand to __*_chk(..., __builtin_dynamic_object_size),
// which falsely aborts with SIGABRT on valid cross-TU COMMON indexing AND
// degrades scalar alias_store() into out-of-line __memcpy_chk@PLT calls.
// Calling the compiler builtins directly preserves identical TBAA-safe,
// unaligned-safe, register-inlined codegen without per-TU object-size aborts.
__attribute__((always_inline)) inline void* raw_memcpy(
        void* dst, const void* src, std::size_t n) noexcept {
#if defined(__GNUC__) || defined(__clang__)
    return __builtin_memcpy(dst, src, n);
#else
    return std::memcpy(dst, src, n);
#endif
}
__attribute__((always_inline)) inline void* raw_memmove(
        void* dst, const void* src, std::size_t n) noexcept {
#if defined(__GNUC__) || defined(__clang__)
    return __builtin_memmove(dst, src, n);
#else
    return std::memmove(dst, src, n);
#endif
}
__attribute__((always_inline)) inline void* raw_memset(
        void* dst, int c, std::size_t n) noexcept {
#if defined(__GNUC__) || defined(__clang__)
    return __builtin_memset(dst, c, n);
#else
    return std::memset(dst, c, n);
#endif
}
inline std::size_t raw_fread(
        void* dst, std::size_t sz, std::size_t nm, std::FILE* fp) {
    // Volatile pointer copy hides per-TU COMMON extent from glibc __fread_chk.
    void* volatile vp = dst;
    return std::fread(vp, sz, nm, fp);
}
} // namespace detail
} // namespace f2c

// ── Character buffer helper (for CHARACTER*(*) function result) ──
// Copies a string to a char buffer with Fortran space-padding semantics
inline void f2c_strcpy(char* dst, size_t dst_len, const char* src, size_t src_len) {
    size_t copy = src_len < dst_len ? src_len : dst_len;
    if (copy) f2c::detail::raw_memcpy(dst, src, copy);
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
__extension__ using f2c_i16 = __int128; // INTEGER*16 (GNU extension; gfortran-only)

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
namespace f2c {
template<size_t N> class fstring;
template<typename T> struct common_ref;
template<typename T> struct is_common_ref : std::false_type {};
template<typename T> struct is_common_ref<common_ref<T>> : std::true_type {};

namespace detail {
template<typename T> struct _is_fstring_ref_elem : std::false_type {};
template<size_t N> struct _is_fstring_ref_elem<fstring<N>> : std::true_type {};
} // namespace detail
} // namespace f2c

struct iomsg_var {
    char* ptr = nullptr;
    size_t len = 0;

    bool is_bound() const { return ptr != nullptr; }

    template<typename T,
             std::enable_if_t<!f2c::is_common_ref<std::decay_t<T>>::value, int> = 0>
    void bind(T& v) {
        ptr = v.data();
        len = v.capacity();
    }

    template<typename T>
    void bind(f2c::common_ref<T> v) {
        if (v._ptr) bind(*v._ptr);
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
    void bind(T&& v) {
        using Elem = std::remove_cv_t<std::remove_pointer_t<decltype(&v)>>;
        ptr = const_cast<void*>(static_cast<const volatile void*>(&v));
        elem_size = sizeof(Elem);
    }

    // The value's type is whatever the CALLER computed in (f2c_i4, f2c_i8,
    // or a plain int); the WIDTH to store through comes from the bound
    // variable's own size.  Uses std::memcpy so storing into an aliased or
    // unaligned COMMON/EQUIVALENCE IOSTAT target is always TBAA- and
    // alignment-safe.
    template<typename V>
    void assign(V val) {
        if (!ptr) return;
        if (elem_size == sizeof(int64_t)) {
            int64_t tmp = static_cast<int64_t>(val);
            f2c::detail::raw_memcpy(ptr, &tmp, sizeof(tmp));
        } else if (elem_size == sizeof(int32_t)) {
            int32_t tmp = static_cast<int32_t>(val);
            f2c::detail::raw_memcpy(ptr, &tmp, sizeof(tmp));
        } else if (elem_size == sizeof(int16_t)) {
            int16_t tmp = static_cast<int16_t>(val);
            f2c::detail::raw_memcpy(ptr, &tmp, sizeof(tmp));
        } else if (elem_size == sizeof(int8_t)) {
            int8_t tmp = static_cast<int8_t>(val);
            f2c::detail::raw_memcpy(ptr, &tmp, sizeof(tmp));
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

// The LOGICAL literals emitted into generated code.  Named by WIDTH
// (F2C_TRUE4 / F2C_TRUE8) because a 4-byte LOGICAL and an 8-byte LOGICAL are
// different types on the ABI — passing the 4-byte one where the callee reads
// 8 bytes is the same width bug f2c_arg widening exists to prevent.
// Defined as macros expanding to prvalue constructor calls rather than
// namespace-scope ``inline constexpr`` variables so references inside OpenMP
// ``default(none)`` regions do not require unlisted variables in data-sharing
// clauses (g++ rejects ``F2C_TRUE4`` / ``F2C_FALSE4`` when they are variables).
#define F2C_TRUE4  (f2c_l4(F2C_LOGICAL_TRUE_4))
#define F2C_FALSE4 (f2c_l4(0))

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

// Macros rather than namespace-scope variables for the same OpenMP
// ``default(none)`` reason as F2C_TRUE4 / F2C_FALSE4 above.
#define F2C_TRUE8  (f2c_l8(F2C_LOGICAL_TRUE_8))
#define F2C_FALSE8 (f2c_l8(0))

// OpenMP reductions for the LOGICAL wrapper types.  f2c_l4/f2c_l8 are class
// types, so OpenMP's built-in ``||``/``&&`` reduction identifiers are not
// available for them (g++: "user defined reduction not found").  Declare the
// Fortran logical reductions once, here, where the types are defined.
// Fortran ``!$omp reduction(.or.: flag)`` / ``.and.`` lowers to the C
// operators ``||`` / ``&&`` (see lowering/bound_omp.py), so the declarations
// use those identifiers.  f2c_l1/f2c_l2/f2c_l16 are integral types and use
// OpenMP's built-in reduction.
#ifdef _OPENMP
// The initializer is restricted by the OpenMP grammar to literals and the
// omp_priv/omp_orig variables, so spell the logical values as constructor
// calls on literal arguments rather than naming the F2C_TRUE/FALSE globals.
#pragma omp declare reduction(|| : f2c_l4 : omp_out = omp_out || omp_in) \
    initializer(omp_priv = f2c_l4(false))
#pragma omp declare reduction(&& : f2c_l4 : omp_out = omp_out && omp_in) \
    initializer(omp_priv = f2c_l4(F2C_LOGICAL_TRUE_4))
#pragma omp declare reduction(|| : f2c_l8 : omp_out = omp_out || omp_in) \
    initializer(omp_priv = f2c_l8(false))
#pragma omp declare reduction(&& : f2c_l8 : omp_out = omp_out && omp_in) \
    initializer(omp_priv = f2c_l8(F2C_LOGICAL_TRUE_8))
#endif

// LOGICAL widths that are DISTINCT types (f2c_l1/f2c_l2 are plain int8_t/
// int16_t).  A read of one of these cannot ride the integral path: f2c_l4 and
// f2c_l8 are class types, so `std::is_integral_v<T>` is false and the L edit
// descriptor silently consumed nothing — `READ(NIN,FMT=9984)SNAMET,LTESTT`
// with 9984 = (A10,L2) left LTESTT at .FALSE., and all 17 BLAS Level-2
// routines printed "WAS NOT TESTED".
template<typename T> struct is_f2c_logical : std::false_type {};
template<> struct is_f2c_logical<f2c_l4> : std::true_type {};
template<> struct is_f2c_logical<f2c_l8> : std::true_type {};

__extension__ using f2c_l16 = __int128; // LOGICAL*16 (GNU extension; gfortran-only)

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
    // A DOUBLE literal or operand: without this, ``f2c_c8(2.5)`` is
    // AMBIGUOUS — ``double -> f2c_r4`` and ``double -> int`` are both plain
    // conversions, so neither constructor outranks the other (measured:
    // ``static_cast<f2c_c8>(2.5)`` from a REAL(8) ac-value under an
    // ``[complex :: ...]`` type-spec, gap_dg_pr69514_2).  DELIBERATELY
    // one-argument only: a two-argument double form would compete with the
    // float pair for ``f2c_c8{3, 4}``, where both ``int -> f2c_r4`` and
    // ``int -> f2c_r8`` are plain conversions and the braced call is again
    // ambiguous (measured: parameters_2).
    f2c_c8(f2c_r8 v) : r(static_cast<f2c_r4>(v)), i(0) {}
    // Any integer width other than `int` — see the note on f2c_c16's
    // templated constructor: `long` is equally convertible to `int` and to
    // `f2c_r4`, so `f2c_c8(long)` is AMBIGUOUS without this.
    template<typename I, typename = std::enable_if_t<std::is_integral<I>::value>>
    f2c_c8(I v) : r(static_cast<f2c_r4>(v)), i(0) {}
    // A COMPLEX*16 VALUE into a COMPLEX*8 object — the narrowing Fortran
    // permits (7.4.4.2: the kinds need not match; the value converts).  The
    // ASSIGNMENT below has always existed; the CONSTRUCTOR did not, so every
    // INITIALIZER failed while every assignment worked: ``complex*8 :: x =
    // (3,4)`` is copy-initialization, and a ``f2c_c16`` literal has no
    // converting constructor to reach it.  Measured under ``-fdefault-real-8``
    // (the i8 configuration), where a bare ``(3,4)`` IS complex(8) and the
    // target ``complex*8`` is 8 bytes: "conversion from 'f2c_c16' to
    // non-scalar type 'f2c_c8' requested" (data_17's DATA constants).
    f2c_c8(const f2c_c16& o) : r(static_cast<f2c_r4>(o.r)),
                               i(static_cast<f2c_r4>(o.i)) {}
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
// ── Any OTHER integer width against a COMPLEX ────────────────────────
// An -i8 build spells an INTEGER scalar `f2c_i8` (``int64_t``), which is
// neither ``int`` nor a floating type.  With only the ``int`` forms above as
// integer candidates, ``f2c_i8 * f2c_c8`` matched ``(int)``, ``(f2c_r4)`` and
// ``(f2c_r8)`` equally well — each needs one conversion and the three are
// equally ranked — so the expression was AMBIGUOUS and the TU did not
// compile.  It compiled on -i4, where the scalar IS ``int``, which is what
// made this a WIDTH-dependent build failure rather than an obvious one
// (measured: gap_dg_array_constructor_34's ``-2 * pi * f2c_c8(0,1)``, and
// gap_dg_pr69514_2 the same way).
//
// The rule is the one this header already states for the f2c_c16
// constructors and operator=: a template that DEDUCES the argument's exact
// type, so its conversion sequence is the identity — strictly better than
// every non-template candidate, and no existing call changes meaning (cf.
// the zblat3_64 ``f2c_c16``/``f2c_i8`` ambiguity it fixes).
//
// ALL FOUR OPERATORS are covered together, not just the reported one: after
// ``*`` was fixed the same line failed on ``/``.  ``operator/(I, CT)`` needs
// its own body regardless — INTEGER / COMPLEX is a full complex division,
// not element-wise scaling — and it stayed ambiguous when only the scaling
// forms were widened (caught by tests/runtime/complex_int_width_scaling.cpp).
//
// ``std::is_integral`` keeps a floating scalar off these: a REAL must keep
// going through the ``f2c_r4``/``f2c_r8`` overloads, not truncate here.
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c8 operator*(I s, f2c_c8 a) {
    const f2c_r4 c = static_cast<f2c_r4>(s);
    return {c * a.r, c * a.i};
}
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c8 operator*(f2c_c8 a, I s) {
    const f2c_r4 c = static_cast<f2c_r4>(s);
    return {a.r * c, a.i * c};
}
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c8 operator/(f2c_c8 a, I s) {
    const f2c_r4 c = static_cast<f2c_r4>(s);
    return {a.r / c, a.i / c};
}
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c8 operator+(I s, f2c_c8 a) {
    return {static_cast<f2c_r4>(s) + a.r, a.i};
}
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c8 operator-(I s, f2c_c8 a) {
    return {static_cast<f2c_r4>(s) - a.r, -a.i};
}
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c8 operator+(f2c_c8 a, I s) {
    return {a.r + static_cast<f2c_r4>(s), a.i};
}
// INTEGER / COMPLEX is a FULL complex division, so it cannot delegate to the
// scaling forms above — its own body, and its own template (see the note).
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c8 operator/(I s, f2c_c8 a) {
    double qr, qi;
    f2c_complex_div_parts(static_cast<double>(s), 0.0, a.r, a.i, qr, qi);
    return {static_cast<f2c_r4>(qr), static_cast<f2c_r4>(qi)};
}
// The COMPLEX*16 face of the SAME rule.  ``f2c_c16`` had the identical gap —
// ``(int)`` forms and nothing wider — so any -i8 build with COMPLEX*16
// arithmetic failed to compile.  Verified with a two-line probe before
// writing it, not assumed either way.
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c16 operator*(I s, f2c_c16 a) {
    const f2c_r8 c = static_cast<f2c_r8>(s);
    return {c * a.r, c * a.i};
}
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c16 operator*(f2c_c16 a, I s) {
    const f2c_r8 c = static_cast<f2c_r8>(s);
    return {a.r * c, a.i * c};
}
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c16 operator/(f2c_c16 a, I s) {
    const f2c_r8 c = static_cast<f2c_r8>(s);
    return {a.r / c, a.i / c};
}
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c16 operator/(I s, f2c_c16 a) {
    double qr, qi;
    f2c_complex_div_parts(static_cast<double>(s), 0.0, a.r, a.i, qr, qi);
    return {qr, qi};
}
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c16 operator+(I s, f2c_c16 a) {
    return {static_cast<f2c_r8>(s) + a.r, a.i};
}
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c16 operator-(I s, f2c_c16 a) {
    return {static_cast<f2c_r8>(s) - a.r, -a.i};
}
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c16 operator+(f2c_c16 a, I s) {
    return {a.r + static_cast<f2c_r8>(s), a.i};
}
template<typename I,
         typename = std::enable_if_t<std::is_integral<I>::value>,
         typename = std::enable_if_t<!std::is_same_v<I, int>>>
inline f2c_c16 operator-(f2c_c16 a, I s) {
    return {a.r - static_cast<f2c_r8>(s), a.i};
}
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
inline f2c_l4 operator==(f2c_c16 a, f2c_r4 s) { return f2c_l4(a.r == static_cast<f2c_r8>(s) && a.i == f2c_r8{0} ? F2C_LOGICAL_TRUE_4 : 0); }
inline f2c_l4 operator!=(f2c_c16 a, f2c_r4 s) { return f2c_l4(a.r != static_cast<f2c_r8>(s) || a.i != f2c_r8{0} ? F2C_LOGICAL_TRUE_4 : 0); }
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

// OpenMP reductions for the COMPLEX wrapper types.  f2c_c8/f2c_c16 are class
// types, so OpenMP's built-in ``+``/``*`` reduction identifiers are not
// available for them (g++: "user defined reduction not found").  Declare the
// non-deprecated Fortran complex reductions once, here, after their compound
// arithmetic operators are defined.  (``-`` is deprecated since OpenMP 5.2.)
#ifdef _OPENMP
#pragma omp declare reduction(+ : f2c_c8 : omp_out += omp_in) \
    initializer(omp_priv = f2c_c8(0.0f, 0.0f))
#pragma omp declare reduction(* : f2c_c8 : omp_out *= omp_in) \
    initializer(omp_priv = f2c_c8(1.0f, 0.0f))
#pragma omp declare reduction(+ : f2c_c16 : omp_out += omp_in) \
    initializer(omp_priv = f2c_c16(0.0, 0.0))
#pragma omp declare reduction(* : f2c_c16 : omp_out *= omp_in) \
    initializer(omp_priv = f2c_c16(1.0, 0.0))
#endif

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
// Legacy array_like / array_section predicates retired in Phase 1d in favor
// of the closed opt-in registry ``f2c::array_traits<A>`` (array_traits.h)
// and ``f2c::is_f2c_char_scalar<T>`` for CHARACTER scalar byte-size queries.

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

// ── Strict-aliasing & unaligned-safe scalar access primitives ──
// Used by C1 (EQUIVALENCE), C2 (COMMON), C3 (F77 void* dummies), and C4
// (Cray pointers).  Value-loading std::memcpy compiles to a single register
// load/store and auto-vectorizes under GCC & Clang -O3 -fstrict-aliasing,
// while remaining 100% UB-free at unaligned byte offsets and immune to
// attribute stripping across auto&, templates, and const T& parameters.
template<typename T>
inline constexpr bool _is_alias_memcpy_v =
    std::is_trivially_copyable_v<T>
    && !std::is_same_v<T, bool>
    && (std::is_arithmetic_v<T>
        || std::is_same_v<T, f2c_l4>
        || std::is_same_v<T, f2c_l8>
        || std::is_same_v<T, f2c_c8>
        || std::is_same_v<T, f2c_c16>
        || std::is_same_v<T, f2c_c32>);

template<typename T>
__attribute__((always_inline)) inline T alias_load(const void* p) noexcept {
    if constexpr (_is_alias_memcpy_v<T>) {
        T v;
        detail::raw_memcpy(&v, p, sizeof(T));
        return v;
    } else {
        return *static_cast<const T*>(p);
    }
}

template<typename T>
__attribute__((always_inline)) inline void alias_store(void* p, const T& v) noexcept {
    if constexpr (_is_alias_memcpy_v<T>) {
        detail::raw_memcpy(p, &v, sizeof(T));
    } else {
        *static_cast<T*>(p) = v;
    }
}

namespace detail {
// Unwrap common_ref<T> to T, otherwise identity.
template<typename T, bool = is_common_ref<T>::value>
struct unwrap_common_ref { using type = T; };
template<typename T>
struct unwrap_common_ref<T, true> { using type = typename T::value_type; };

// Non-template conversion operator base for common_ref<T>.
// Keeping `operator T() const` / `operator T&()` non-template is essential so
// standard C++ implicit conversion sequences (e.g. common_ref<int> -> unsigned,
// common_ref<float> -> double, common_ref<double> - double) resolve cleanly.
template<typename Derived, typename T, bool UseMemcpy>
struct common_ref_access {
    operator T&()             { return *static_cast<Derived*>(this)->_ptr; }
    operator const T&() const { return *static_cast<const Derived*>(this)->_ptr; }
};

template<typename Derived, typename T>
struct common_ref_access<Derived, T, true> {
    __attribute__((always_inline)) operator T() const noexcept {
        return alias_load<T>(static_cast<const Derived*>(this)->_ptr);
    }
};
} // namespace detail

// ── Non-owning COMMON / EQUIVALENCE / F77-view aliasing reference ──
// For trivially-copyable numeric/logical/complex scalars (uses_memcpy == true),
// every load and store executes via std::memcpy so TBAA never misoptimizes
// cross-type storage association and unaligned offsets never trigger UB.
// Crucially, uses_memcpy exposes value-returning `operator T() const` rather
// than `operator T&()` so binding to `const T&` (std::max, write_list, etc.)
// cannot strip aliasing protection.  Non-memcpy types (fstring<N>, derived
// types, descriptors) retain reference access.
template<typename T>
struct common_ref : detail::common_ref_access<common_ref<T>, T, _is_alias_memcpy_v<T>> {
    using value_type = T;
    static constexpr bool uses_memcpy = _is_alias_memcpy_v<T>;
    T* _ptr;

    common_ref() noexcept : _ptr(nullptr) {}
    explicit common_ref(void* p) noexcept : _ptr(static_cast<T*>(p)) {}
    common_ref(const common_ref&) = default;

    // Bind to COMMON block memory at base+offset, updating offset.
    void _bind(char* base, int& offset) {
        constexpr int _align = (int)alignof(T) > 0 ? (int)alignof(T) : 1;
        offset = (offset + _align - 1) / _align * _align;
        _ptr = reinterpret_cast<T*>(base + offset);
        offset += static_cast<int>(sizeof(T));
    }

    __attribute__((always_inline)) T _load() const noexcept {
        return alias_load<T>(_ptr);
    }
    __attribute__((always_inline)) void _store(const T& v) noexcept {
        alias_store<T>(_ptr, v);
    }

    __attribute__((always_inline)) common_ref& operator=(const T& v) {
        _store(v);
        return *this;
    }

    // common_ref-to-common_ref assignment copies the VALUE, not the pointer.
    __attribute__((always_inline)) common_ref& operator=(const common_ref& other) {
        _store(other._load());
        return *this;
    }

    // Cross-type assignment: common_ref<T> = common_ref<U>
    template<typename U>
    __attribute__((always_inline)) common_ref& operator=(const common_ref<U>& other) {
        _store(static_cast<T>(other._load()));
        return *this;
    }

    // Direct assignment for fstring<N> from any RHS accepted by fstring<N>::operator=
    // (const char*, std::string, fstring<M>, fstring_view, _fstr_concat, etc.).
    template<typename Rhs, typename U = T,
             std::enable_if_t<detail::_is_fstring_ref_elem<U>::value
                              && !is_common_ref<std::decay_t<Rhs>>::value
                              && !std::is_same_v<std::decay_t<Rhs>, T>, int> = 0>
    auto operator=(const Rhs& rhs) -> decltype(*_ptr = rhs, *this) {
        *_ptr = rhs;
        return *this;
    }

    // Compound assignment and increment/decrement for memcpy-backed scalars.
    template<typename U, typename V = T, std::enable_if_t<_is_alias_memcpy_v<V>, int> = 0>
    __attribute__((always_inline)) common_ref& operator+=(const U& rhs) {
        using RU = typename detail::unwrap_common_ref<std::decay_t<U>>::type;
        T cur = _load();
        cur += static_cast<RU>(rhs);
        _store(cur);
        return *this;
    }
    template<typename U, typename V = T, std::enable_if_t<_is_alias_memcpy_v<V>, int> = 0>
    __attribute__((always_inline)) common_ref& operator-=(const U& rhs) {
        using RU = typename detail::unwrap_common_ref<std::decay_t<U>>::type;
        T cur = _load();
        cur -= static_cast<RU>(rhs);
        _store(cur);
        return *this;
    }
    template<typename U, typename V = T, std::enable_if_t<_is_alias_memcpy_v<V>, int> = 0>
    __attribute__((always_inline)) common_ref& operator*=(const U& rhs) {
        using RU = typename detail::unwrap_common_ref<std::decay_t<U>>::type;
        T cur = _load();
        cur *= static_cast<RU>(rhs);
        _store(cur);
        return *this;
    }
    template<typename U, typename V = T, std::enable_if_t<_is_alias_memcpy_v<V>, int> = 0>
    __attribute__((always_inline)) common_ref& operator/=(const U& rhs) {
        using RU = typename detail::unwrap_common_ref<std::decay_t<U>>::type;
        T cur = _load();
        cur /= static_cast<RU>(rhs);
        _store(cur);
        return *this;
    }
    template<typename V = T, std::enable_if_t<std::is_arithmetic_v<V> && !std::is_same_v<V, bool>, int> = 0>
    __attribute__((always_inline)) common_ref& operator++() noexcept {
        T cur = _load(); ++cur; _store(cur); return *this;
    }
    template<typename V = T, std::enable_if_t<std::is_arithmetic_v<V> && !std::is_same_v<V, bool>, int> = 0>
    __attribute__((always_inline)) T operator++(int) noexcept {
        T cur = _load(); T old = cur; ++cur; _store(cur); return old;
    }
    template<typename V = T, std::enable_if_t<std::is_arithmetic_v<V> && !std::is_same_v<V, bool>, int> = 0>
    __attribute__((always_inline)) common_ref& operator--() noexcept {
        T cur = _load(); --cur; _store(cur); return *this;
    }
    template<typename V = T, std::enable_if_t<std::is_arithmetic_v<V> && !std::is_same_v<V, bool>, int> = 0>
    __attribute__((always_inline)) T operator--(int) noexcept {
        T cur = _load(); T old = cur; --cur; _store(cur); return old;
    }

    // Allow use in boolean contexts (if, while, etc.) for integer/logical types
    explicit operator bool() const { return static_cast<bool>(_load()); }

    // Allow ptr resolution (yields storage address, not wrapper address)
    T* operator&() noexcept { return _ptr; }
    const T* operator&() const noexcept { return _ptr; }

    // Forward len() for string types (needed by write.h)
    template<typename U = T>
    auto len() const -> decltype(std::declval<U>().len(), size_t()) { return _ptr->len(); }

    // Forward fstring<N> buffer/substring surface so INQUIRE(NAME=...),
    // IOMSG=, .substr(), .write_substr(), and 1-based char indexing work on
    // COMMON/EQUIVALENCE CHARACTER scalars identically to plain fstring<N>.
    // Restricted strictly to fstring<N> so numeric/derived/descriptor
    // common_ref<T> never satisfy f2c_has_data_ptr.
    template<typename U = T,
             std::enable_if_t<detail::_is_fstring_ref_elem<U>::value, int> = 0>
    char* data() { return _ptr->data(); }
    template<typename U = T,
             std::enable_if_t<detail::_is_fstring_ref_elem<U>::value, int> = 0>
    const char* data() const { return _ptr->data(); }
    template<typename U = T,
             std::enable_if_t<detail::_is_fstring_ref_elem<U>::value, int> = 0>
    size_t capacity() const { return _ptr->capacity(); }
    template<typename U = T,
             std::enable_if_t<detail::_is_fstring_ref_elem<U>::value, int> = 0>
    size_t size() const { return _ptr->size(); }
    template<typename U = T,
             std::enable_if_t<detail::_is_fstring_ref_elem<U>::value, int> = 0>
    char& operator()(size_t i) { return (*_ptr)(i); }
    template<typename U = T,
             std::enable_if_t<detail::_is_fstring_ref_elem<U>::value, int> = 0>
    char operator()(size_t i) const { return (*_ptr)(i); }
    template<typename U = T,
             std::enable_if_t<detail::_is_fstring_ref_elem<U>::value, int> = 0>
    auto substr(size_t i, size_t j) const { return _ptr->substr(i, j); }
    template<typename U = T,
             std::enable_if_t<detail::_is_fstring_ref_elem<U>::value, int> = 0>
    auto substr_from(size_t i) const { return _ptr->substr_from(i); }
    template<typename... Args, typename U = T,
             std::enable_if_t<detail::_is_fstring_ref_elem<U>::value, int> = 0>
    auto write_substr(Args&&... args)
        -> decltype(std::declval<U&>().write_substr(std::forward<Args>(args)...)) {
        return _ptr->write_substr(std::forward<Args>(args)...);
    }

    // Forward the section notation for string members.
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

    // Forward bind_to() for POINTER members of a COMMON block.
    template<typename A, typename U = T>
    auto bind_to(A& target) -> decltype(std::declval<U&>().bind_to(target)) {
        return _ptr->bind_to(target);
    }

    // Forward to_arr() for array-valued POINTER members of a COMMON block.
    template<typename U = T>
    auto to_arr() const -> decltype(std::declval<const U&>().to_arr()) {
        return _ptr->to_arr();
    }
};

// Reinterpret a storage-associated base (pointer, buffer, array, or common_ref)
// as a strict-aliasing- and alignment-safe common_ref<T> at byte_off.
template <typename T, typename Base>
inline common_ref<T> alias(Base&& base, std::ptrdiff_t byte_off = 0) noexcept {
    return common_ref<T>(detail::alias_ptr_impl(base, 0) + byte_off);
}

}   // namespace f2c

// ── Non-intrusive array protocol registry (Phase 1a) ──
#include "array_traits.h"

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
// The trait ``is_common_ref`` and ``detail::unwrap_common_ref`` are declared
// above beside ``common_ref`` (ahead of the runtime includes).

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
             !is_common_ref<typename std::decay<U>::type>::value &&
             !is_scalar_ptr<typename std::decay<U>::type>::value>>
inline auto operator==(const common_ref<T>& a, const U& b)
    -> decltype(b == static_cast<const T&>(a)) {
    return b == static_cast<const T&>(a);
}
template<typename T, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value &&
             !is_scalar_ptr<typename std::decay<U>::type>::value>>
inline auto operator==(const U& a, const common_ref<T>& b)
    -> decltype(a == static_cast<const T&>(b)) {
    return a == static_cast<const T&>(b);
}
template<typename T, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value &&
             !is_scalar_ptr<typename std::decay<U>::type>::value>>
inline auto operator!=(const common_ref<T>& a, const U& b)
    -> decltype(b != static_cast<const T&>(a)) {
    return b != static_cast<const T&>(a);
}
template<typename T, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value &&
             !is_scalar_ptr<typename std::decay<U>::type>::value>>
inline auto operator!=(const U& a, const common_ref<T>& b)
    -> decltype(a != static_cast<const T&>(b)) {
    return a != static_cast<const T&>(b);
}
template<typename T, typename U>
inline auto operator==(const common_ref<T>& a, const common_ref<U>& b)
    -> decltype(static_cast<const T&>(a) == static_cast<const U&>(b)) {
    return static_cast<const T&>(a) == static_cast<const U&>(b);
}
template<typename T, typename U>
inline auto operator!=(const common_ref<T>& a, const common_ref<U>& b)
    -> decltype(static_cast<const T&>(a) != static_cast<const U&>(b)) {
    return static_cast<const T&>(a) != static_cast<const U&>(b);
}

// ── Where the SCALAR-descriptor value comparison lives ──────────
//
// ``str /= 'abc'`` where ``str`` is a CHARACTER ALLOCATABLE/POINTER compares
// the POINTEE's value (F2018 10.1.4.1).  That set lives in f2c_scalar_ptr.h,
// beside the container it describes (``operator T&()``); it was once
// duplicated HERE, which made every ``scalar_ptr<T> != value`` ambiguous — a
// single value accessor must have a single definition.
//
// What this header states is the tie between the two wrappers: the set above
// excludes a ``scalar_ptr`` operand, so ``p == c`` resolves in the
// container's own set instead of competing with it.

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
    const UT all_ones = static_cast<UT>(~UT(0));
    const UT field = n >= bits ? all_ones
                               : static_cast<UT>(all_ones >> (bits - n));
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
    void bind(T&& v) {
        using Elem = typename unwrap_common_ref<std::decay_t<T>>::type;
        _ptr = const_cast<void*>(static_cast<const volatile void*>(&v));
        _width = sizeof(Elem);
        _put = [](void* p, long long x) {
            Elem tmp = static_cast<Elem>(x);
            alias_store<Elem>(p, tmp);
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
    void bind(T&& v) {
        using Elem = typename unwrap_common_ref<std::decay_t<T>>::type;
        _ptr = const_cast<void*>(static_cast<const volatile void*>(&v));
        _put = [](void* p, bool x) {
            Elem tmp = Elem(x ? F2C_LOGICAL_TRUE_4 : 0);
            alias_store<Elem>(p, tmp);
        };
    }

    void assign(bool x) {
        if (_put) _put(_ptr, x);
    }
};

} // namespace detail

} // namespace f2c

// Trait: type exposes a pointer-returning data() (array views/temporaries)
template<typename T, typename = void>
struct f2c_has_data_ptr : std::false_type {};
template<typename T>
struct f2c_has_data_ptr<T, std::void_t<decltype(std::declval<T&>().data())>>
    : std::is_pointer<decltype(std::declval<T&>().data())> {};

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

// The same for a CALL RESULT (``call field_data_set(this, get_ptr())``): a
// function returning a descriptor is a PRVALUE, which no lvalue-reference
// parameter can bind.  The temporary it materializes lives until the end of
// the full-expression — the call — which is the identical lifetime argument
// the ``fstring_view`` overload below states; a callee that writes through
// an INTENT(OUT) descriptor writes into that temporary and the write is
// discarded, exactly as a function result passed to an INTENT(OUT) dummy
// would be.  ``const T&&`` so it binds rvalues ONLY and never competes with
// the lvalue form (gap_dg_pr99602b's ``descriptor_object(get_par_data_ptr(...))``).
template<typename T, typename D = std::decay_t<T>,
         std::enable_if_t<is_abi_descriptor<D>::value, int> = 0>
inline void* descriptor_object(const T&& d) {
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


// The DESIGNATED object of a non-descriptor-dummy actual: the bytes the
// object holds, not the wrapper object that holds them.
//
// ``scalar_ptr`` and ``fstring_view`` state their own answer above; this is
// the remaining shape — a descriptor whose storage is reached through
// ``data()``, of which a deferred-length CHARACTER variable
// (``fortran_char``) is the case calls actually reach.  Without it the call
// site had to spell ``f2c_arg(x.data())``, and ``f2c_arg``'s scalar overload
// takes the ADDRESS of its argument — so the callee received the address of
// a temporary pointer instead of the CHARACTER bytes (or, for a derived-type
// descriptor, instead of the object).  ``fstring_view`` is excluded because
// its overload above has the same parameter form and the two would tie.
template<typename T, typename D = std::decay_t<T>,
         std::enable_if_t<f2c_has_data_ptr<D>::value, int> = 0,
         std::enable_if_t<!std::is_same_v<D, fstring_view>, int> = 0>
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

namespace f2c {
// Native-ABI array descriptor (``fortran_array``): mirrors ``c_loc`` so a
// descriptor actual bound to a non-descriptor dummy hands over its element
// storage (or nullptr when unallocated/disassociated).
template<typename T, typename D = std::decay_t<T>,
         std::enable_if_t<!f2c_has_data_ptr<D>::value
                          && f2c_has_base_ptr<D>::value
                          && !std::is_same_v<D, fstring_view>, int> = 0>
inline void* target_object(const T& v) {
    return const_cast<void*>(static_cast<const volatile void*>(
        static_cast<const void*>(v.base())));
}
} // namespace f2c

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

// ── value_of — the VALUE of a parenthesized actual argument ──────────────
//
// ``(x)`` in an argument list is an EXPRESSION, not the designator it
// encloses (F2018 9.4.2 / 15.5.2.4): it has a value but no variable
// identity, so the dummy argument must not alias the enclosed variable and
// a definition of the dummy cannot reach it.  The call site spells that as
// ``f2c_arg(f2c::value_of(x))``: ``value_of`` returns a fresh object (a
// prvalue), whose address ``f2c_arg`` takes, and the temporary lives until
// the end of the full expression — the call.
//
// The generic form is a copy, which is the answer for every object that IS
// its own value (a scalar, an owning array, a CHARACTER string).
namespace f2c {
template<typename T>
inline T value_of(const T& v) { return v; }

// A POINTER's value is its TARGET's value, not the descriptor: copying the
// descriptor would keep the association and let the callee write through
// the copy into the target (measured: ``tryme((k), k)`` wrote 999 into
// ``l`` through the copy where gfortran answers 5).
template<typename T>
inline T value_of(const scalar_ptr<T>& p) { return *p.ptr_; }

// An ARRAY DESCRIPTOR's value is the ARRAY, and it must be a copy of it.
// The generic overload above is a copy CONSTRUCTOR, and for a descriptor
// that is a copy of the SHAPE ONLY: ``fortran_array`` holds the caller's
// data pointer, so ``value_of(y)`` would alias ``y`` — the opposite of what
// the parentheses are for (F2018 9.4.2: ``(y)`` is an expression, so the
// dummy is associated with a temporary).  ``to_arr()`` is the runtime's one
// materialization hook for this object and packs element by element, which
// also makes the result CONTIGUOUS — what a descriptor built over it needs.
template<typename T, int Rank>
inline arr<T, Rank> value_of(const fortran_array<T, Rank>& v) {
    return v.to_arr();
}
template<typename T, int Rank>
inline arr<T, Rank> value_of(const fortran_array_alloc<T, Rank>& v) {
    return v.to_arr();
}
template<typename T>
inline T value_of(const common_ref<T>& v) { return v._load(); }

template<typename T, int... Spec>
inline arr<T, static_cast<int>(sizeof...(Spec)) / 2>
value_of(const farrs_view<T, Spec...>& v) {
    constexpr int R = static_cast<int>(sizeof...(Spec)) / 2;
    std::array<int, R> dims{};
    for (int d = 0; d < R; ++d) dims[d] = farrs_view<T, Spec...>::extent(d);
    arr<T, R> r(dims);
    const int n = v.size();
    for (int i = 0; i < n; ++i) r.data()[i] = v.flat_elem(i);
    return r;
}

template<typename T, int R, bool OneBased>
inline arr<T, R> value_of(const dyn_view<T, R, OneBased>& v) {
    arr<T, R> r(v._dims_array());
    const int n = v.size();
    for (int i = 0; i < n; ++i) r.data()[i] = v.flat_elem(i);
    return r;
}
} // namespace f2c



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
// Unified pointer-array trait covering both ``ptr_array<T, Rank>`` and native
// ``fortran_array<T, Rank>`` pointer descriptors.  Any container opting into
// ``is_pointer_array`` provides ``bind_c_ptr(void*, const ptrdiff_t*, int)``
// and automatically inherits all C_F_POINTER overloads below.
template<typename P> struct is_pointer_array : std::false_type {};
template<typename T, int Rank> struct is_pointer_array<ptr_array<T, Rank>> : std::true_type {};
template<typename T, int Rank> struct is_pointer_array<fortran_array<T, Rank>> : std::true_type {};
template<typename T, int Rank> struct is_pointer_array<fortran_array_alloc<T, Rank>> : std::true_type {};
template<typename P>
inline constexpr bool is_pointer_array_v = is_pointer_array<std::decay_t<P>>::value;

template<typename PtrArr,
         std::enable_if_t<is_pointer_array_v<PtrArr>, int> = 0>
inline void c_f_pointer(void* cptr, PtrArr& fptr, std::initializer_list<int> shape) {
    ptrdiff_t ext[7] = {0, 0, 0, 0, 0, 0, 0};
    int r = 0;
    for (int d : shape) {
        if (r < 7) ext[r++] = d < 0 ? 0 : static_cast<ptrdiff_t>(d);
    }
    fptr.bind_c_ptr(cptr, ext, r);
}

template<typename PtrArr, typename ShapeArr,
         std::enable_if_t<is_pointer_array_v<PtrArr>
                          && is_f2c_array_v<ShapeArr>
                          && std::is_integral_v<f2c_elem_t<ShapeArr>>, int> = 0>
inline void c_f_pointer(void* cptr, PtrArr& fptr, const ShapeArr& shape) {
    using ST = array_traits<std::decay_t<ShapeArr>>;
    ptrdiff_t ext[7] = {0, 0, 0, 0, 0, 0, 0};
    const std::size_t nd = ST::size(shape);
    const int r = nd > 7 ? 7 : static_cast<int>(nd);
    for (int d = 0; d < r; ++d) {
        const ptrdiff_t v = static_cast<ptrdiff_t>(ST::flat_elem(shape, static_cast<std::size_t>(d)));
        ext[d] = v < 0 ? 0 : v;
    }
    fptr.bind_c_ptr(cptr, ext, r);
}

template<typename PtrArr,
         std::enable_if_t<is_pointer_array_v<PtrArr>, int> = 0>
inline void c_f_pointer(void* cptr, PtrArr& fptr) {
    const ptrdiff_t e = cptr != nullptr ? 1 : 0;
    ptrdiff_t ext[7] = {e, e, e, e, e, e, e};
    fptr.bind_c_ptr(cptr, ext, 1);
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

// C_F_PROCPOINTER(CFUNPTR, FPROCPTR) — F2018 16.9.47, C_F_POINTER's
// procedure-pointer counterpart: FPROCPTR becomes associated with the C
// function whose address CFUNPTR holds.  Unlike C_F_POINTER there is no
// target TYPE to interpret and no SHAPE: a procedure pointer designates
// code, and this transpiler models a code address as the same opaque
// ``void*`` the ISO_C_BINDING C_FUNPTR maps to (``type_mapping.
// procedure_designator_cpp_type``), so the association is the assignment
// itself.  FPROCPTR is the POINTER OBJECT, so it is taken by reference —
// the argument strategy is "passthrough" for exactly that reason.
inline void c_f_procpointer(void* cfunptr, void*& fprocptr) {
    fprocptr = cfunptr;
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
#ifndef F2C_NO_POLY
#include "f2c_class_desc.h"
#endif
#if !defined(F2C_NO_WRITE) || !defined(F2C_NO_IO) || !defined(F2C_NO_NAMELIST)
#include "write.h"
#endif
#if !defined(F2C_NO_IO) || !defined(F2C_NO_NAMELIST)
#include "io.h"
#endif
#ifndef F2C_NO_NAMELIST
#include "namelist.h"
#endif
#include "stop.h"

namespace f2c {

// Scalar CHARACTER C_F_POINTER needs the complete view type. CPTR supplies
// only the address, so keep the pointer's declared length even for a null CPTR.
inline void c_f_pointer(void* cptr, fstring_view& fptr) {
    fptr.bind_address(fstring_view(static_cast<char*>(cptr), fptr.len()));
}

// A CHARACTER stop-code (`stop msg`, `error stop msg`) lowers to a
// `fstring_view` when the message is a variable or dummy — a view is a
// (pointer, length) pair, NOT a NUL-terminated C string, so it cannot bind
// `stop(const char*)`.  Print it by length.  Placed here, after
// fortran_string.h (which defines fstring_view) and stop.h; stop.h alone
// predates fstring_view and is included from headers that lack it.
inline void stop(const fstring_view& msg) {
    fprintf(stderr,
#if defined(F2C_COMPILER_GFORTRAN)
            "STOP %.*s\n",
#else
            "%.*s\n",
#endif
            static_cast<int>(msg.len()), msg.data() ? msg.data() : "");
    fflush(stderr);
    fflush(stdout);
    std::exit(0);
}

inline void fortran_error_stop(const fstring_view& msg) {
    fprintf(stderr, "ERROR STOP %.*s\n",
            static_cast<int>(msg.len()), msg.data() ? msg.data() : "");
    fflush(stderr);
    fflush(stdout);
    std::abort();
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

template<size_t M>
inline fstring_view& fstring_view::operator=(const common_ref<fstring<M>>& other) {
    assign(other._ptr->data(), other._ptr->capacity());
    return *this;
}

// ── Hollerith constant: interpret N bytes as a bit pattern stored in f2c_r4 ──
inline f2c_r4 hollerith_to_real(const char* bytes, size_t count) {
    f2c_r4 result = f2c_r4{0};
    size_t n = (count > sizeof(f2c_r4)) ? sizeof(f2c_r4) : count;
    std::memcpy(&result, bytes, n);
    return result;
}

// ── TRANSFER intrinsic — F2018 16.9.204 ───────────────────────
//
// The standard defines TRANSFER by ONE rule and nothing else: the result has
// MOLD's type and type parameters, and its bits are SOURCE's.  This block
// therefore answers exactly two questions, and answers each ONCE:
//
//   (1) which BYTES does SOURCE denote?            ``transfer_bits``
//   (2) how is a value of MOLD's type and shape
//       built from those bytes?                    the ``transfer`` overloads
//
// Both are asked of the Fortran VALUE SHAPES — a CHARACTER value is its
// CHARACTERS, an array value is its elements' bytes in element order, a
// scalar is its own storage — never of the C++ spellings that happen to
// reach here.  The previous overload set was one arm per CONTAINER type, so
// every container it did not name (``poly_array``, a native descriptor, a
// section proxy, an assumed-length CHARACTER dummy) fell through to the
// generic arm and copied the CONTAINER's own fields instead of the value's.
namespace tr_detail {

template<typename A, typename = void> struct has_flat_elem : std::false_type {};
template<typename A> struct has_flat_elem<A, std::void_t<decltype(
    std::declval<const A&>().flat_elem(0))>> : std::true_type {};

template<typename A, typename = void> struct has_to_arr : std::false_type {};
template<typename A> struct has_to_arr<A, std::void_t<decltype(
    std::declval<const A&>().to_arr())>> : std::true_type {};

template<typename A, typename = void> struct has_base : std::false_type {};
template<typename A> struct has_base<A, std::void_t<decltype(
    std::declval<const A&>().base())>> : std::true_type {};

template<typename A, typename = void> struct has_count : std::false_type {};
template<typename A> struct has_count<A, std::void_t<decltype(
    std::declval<const A&>().count())>> : std::true_type {};

template<typename A, typename = void> struct has_size : std::false_type {};
template<typename A> struct has_size<A, std::void_t<decltype(
    std::declval<const A&>().size())>> : std::true_type {};

template<typename A, typename = void> struct has_data : std::false_type {};
template<typename A> struct has_data<A, std::void_t<decltype(
    std::declval<const A&>().data())>> : std::true_type {};

// Is A an ARRAY VALUE?  One member states it: a Fortran array answers
// ``extent(d)``, and no scalar shape in this runtime does.  ``arr``,
// ``farrs``/``farrs_view``, ``ptr_array``, the section proxies,
// ``fortran_array``, ``poly_array``, ``fstrs_view`` and an implied-DO all
// satisfy it; a CHARACTER VALUE (``fstring<N>``, ``fstring_view``,
// ``fstring_dyn``) does not.
template<typename A, typename = void>
struct is_array_value : std::false_type {};
template<typename A>
struct is_array_value<A, std::void_t<
    decltype(std::declval<const A&>().extent(0))>> : std::true_type {};

// The ELEMENT COUNT of an array value.  ``count()`` first — it is the only
// spelling that means ELEMENTS where ``capacity()`` may mean the CHARACTER
// element LENGTH (``fstrs_view``) — then ``size()`` (the native descriptor's
// product), then ``capacity()`` (``arr`` and the rank-one views).
template<typename A>
inline std::size_t element_count(const A& a) {
    if constexpr (has_count<A>::value) {
        return static_cast<std::size_t>(a.count());
    } else if constexpr (has_size<A>::value) {
        return static_cast<std::size_t>(a.size());
    } else {
        return static_cast<std::size_t>(a.capacity());
    }
}

// Element *i*, read through the accessor the SHAPE itself states, so a
// STRIDED view (a section proxy, a descriptor section) contributes its own
// elements rather than the parent's run of storage.  Returned BY VALUE: the
// ``to_arr()`` route materializes a temporary whose element must not be
// referenced after it dies.
template<typename A>
inline auto element_at(const A& a, std::size_t i) {
    if constexpr (has_flat_elem<A>::value) {
        return a.flat_elem(static_cast<int>(i));
    } else if constexpr (has_to_arr<A>::value) {
        auto av = a.to_arr();
        return av.flat_elem(static_cast<int>(i));
    } else if constexpr (has_base<A>::value) {
        return a.base()[i];
    } else {
        return a.data()[i];
    }
}

// The CHARACTERS of one element, appended to *out*.  A CHARACTER element
// contributes its CHARACTERS (its C++ object's pointer and length are not
// its value), a bare ``char`` one byte, everything else its storage.
template<typename E>
inline void append_element_bits(std::string& out, const E& e) {
    using D = std::decay_t<E>;
    if constexpr (std::is_same_v<D, char>) {
        out.push_back(e);
    } else if constexpr (std::is_same_v<D, std::string>) {
        out.append(e);
    } else if constexpr (is_fstring_like<D>::value) {
        if (e.data()) out.append(e.data(), e.size());
    } else {
        out.append(reinterpret_cast<const char*>(&e), sizeof(E));
    }
}

// ── the MOLD's element: its C++ type, its storage width, its characters ──

// The element type MOLD stores, read from the element pointer the container
// itself exposes (``data()``, or ``base()`` for a native descriptor).
// ``fstrs_view`` is the one array value whose element is not a stored
// container type: its elements are runtime-length CHARACTER values, which is
// exactly what ``fstring_dyn`` is.
template<typename M, std::enable_if_t<has_data<M>::value, int> = 0>
inline auto mold_elem_probe(const M& m)
    -> std::remove_cv_t<std::remove_pointer_t<decltype(m.data())>>;
template<typename M, std::enable_if_t<!has_data<M>::value
                                      && has_base<M>::value, int> = 0>
inline auto mold_elem_probe(const M& m)
    -> std::remove_cv_t<std::remove_reference_t<decltype(m.base()[0])>>;

template<typename M, typename = void> struct mold_elem { using type = void; };
template<typename M>
struct mold_elem<M, std::void_t<decltype(
    mold_elem_probe(std::declval<const M&>()))>> {
    using type = decltype(mold_elem_probe(std::declval<const M&>()));
};
template<> struct mold_elem<fstrs_view, void> { using type = fstring_dyn; };

template<typename E>
inline constexpr bool is_char_elem_v =
    std::is_same_v<std::decay_t<E>, char>
    || is_fstring_like<std::decay_t<E>>::value
    || std::is_same_v<std::decay_t<E>, std::string>;

// The BYTES one element of the mold occupies: a CHARACTER element's LEN type
// parameter (a RUN-TIME value for an assumed-length element, which is why it
// is read from the mold), everything else its storage size.
template<typename E, typename M>
inline std::size_t mold_elem_bytes(const M& mold) {
    if constexpr (std::is_same_v<std::decay_t<E>, char>) {
        (void)mold;
        return 1;
    } else if constexpr (std::is_array_v<M>) {
        // A CHARACTER LITERAL mold is ``character(len=M-1)``.
        (void)mold;
        return std::extent_v<M> - 1;
    } else if constexpr (is_fstring_like<std::decay_t<E>>::value) {
        if constexpr (std::is_same_v<std::decay_t<M>, fortran_char>) {
            return mold.size();
        } else {
            return char_array_elem_len(mold);
        }
    } else {
        (void)mold;
        return sizeof(E);
    }
}

template<typename D, typename = void> struct has_resize : std::false_type {};
template<typename D> struct has_resize<D, std::void_t<decltype(
    std::declval<D&>().resize(std::size_t(0)))>> : std::true_type {};

// The writable CHARACTER buffer of one result element, blank-filled to its
// length.  A fixed-width ``fstring<N>`` already has its N characters; a
// runtime-length element takes its length from the mold.
template<typename E>
inline char* element_char_buffer(E& e, std::size_t len) {
    using D = std::decay_t<E>;
    if constexpr (std::is_same_v<D, char>) {
        (void)len;
        return &e;
    } else {
        if constexpr (has_resize<D>::value) e.resize(len);
        std::memset(e.data(), ' ', e.size());
        return e.data();
    }
}

// Build the rank-one result: SIZE elements when SIZE is present, else "the
// number of elements of MOLD needed to hold the bits of SOURCE"
// (F2018 16.9.204).  A CHARACTER element takes its own CHARACTERS from the
// source's byte sequence; a numeric one takes ``sizeof`` bytes.
template<typename E, typename M>
inline arr<E, 1> make_array_result(const std::string& bits, const M& mold,
                                   long long given_size) {
    const std::size_t elem_bytes = mold_elem_bytes<E>(mold);
    const long long n = (given_size >= 0)
        ? given_size
        : (elem_bytes
               ? static_cast<long long>((bits.size() + elem_bytes - 1)
                                        / elem_bytes)
               : 0);
    arr<E, 1> r(std::array<int, 1>{n > 0 ? static_cast<int>(n) : 1});
    if (n <= 0) {
        r.clear();
        return r;
    }
    if constexpr (is_char_elem_v<E>) {
        std::size_t pos = 0;
        for (long long i = 0; i < n; ++i) {
            char* dst = element_char_buffer(r.data()[i], elem_bytes);
            const std::size_t left = bits.size() - pos;
            const std::size_t take =
                left < elem_bytes ? left : elem_bytes;
            if (take) std::memcpy(dst, bits.data() + pos, take);
            pos += elem_bytes;
        }
    } else {
        const std::size_t dst_bytes =
            static_cast<std::size_t>(n) * sizeof(E);
        std::memset(r.data(), 0, dst_bytes);
        std::memcpy(r.data(), bits.data(),
                    bits.size() < dst_bytes ? bits.size() : dst_bytes);
    }
    return r;
}

}  // namespace tr_detail

// ── (1) the BYTES SOURCE denotes ──────────────────────────────

inline std::string transfer_bits(std::nullptr_t) {
    void* p = nullptr;
    return std::string(reinterpret_cast<const char*>(&p), sizeof(p));
}

// A CHARACTER VALUE: its characters.  ``fstring<N>``, the runtime-length
// ``fstring_view``/``fstring_dyn``, a substring proxy and the deferred-length
// descriptor all spell the same two accessors.
template<typename T, std::enable_if_t<
    is_fstring_like<std::decay_t<T>>::value, int> = 0>
inline std::string transfer_bits(const T& v) {
    if (!v.data()) return std::string();
    return std::string(v.data(), v.size());
}

// A runtime-width CHARACTER VALUE (a concatenation / TRIM / REPEAT result):
// its characters, exactly as above.
inline std::string transfer_bits(const std::string& v) { return v; }

// A CHARACTER LITERAL: N-1 characters (the bracket carries a terminating NUL).
template<std::size_t N>
inline std::string transfer_bits(const char (&v)[N]) {
    return std::string(v, N - 1);
}

// An ASSUMED-LENGTH CHARACTER ARRAY (``fstrs_view``) is a FLAT buffer of
// ``count() * LEN`` characters — its ``capacity()`` is the element LENGTH.
inline std::string transfer_bits(const fstrs_view& v) {
    if (!v.data()) return std::string();
    std::string out;
    const int n = static_cast<int>(v.count());
    const std::size_t el = v.size();
    out.reserve(static_cast<std::size_t>(n) * el);
    for (int i = 0; i < n; ++i) {
        auto e = v.flat_elem(i);
        if (e.data()) out.append(e.data(), e.size());
    }
    return out;
}

#ifndef F2C_NO_POLY
// An UNLIMITED-POLYMORPHIC value: the bytes of its DYNAMIC value, which only
// its tag knows (the descriptor holds a pointer, a tag and a length, never
// the value itself).
inline std::string transfer_bits(const poly& v) {
    if (!v.data || !v.type) return std::string();
    const std::size_t n = (v.type->category == poly_character)
                              ? v.len : v.type->size;
    return std::string(static_cast<const char*>(v.data), n);
}
template<int N>
inline std::string transfer_bits(const poly_array<N>& v) {
    if (!v.data()) return std::string();
    return std::string(static_cast<const char*>(v.data()),
                       v.capacity() * v.stride());
}
#endif

// An ARRAY VALUE of any spelling: its ELEMENTS' bytes, in element order.
// A CHARACTER element contributes its CHARACTERS, so a CHARACTER array
// denotes exactly the concatenation of its elements.
template<typename A, std::enable_if_t<
    tr_detail::is_array_value<std::decay_t<A>>::value, int> = 0>
inline std::string transfer_bits(const A& a) {
    std::string out;
    const std::size_t n = tr_detail::element_count(a);
    for (std::size_t i = 0; i < n; ++i) {
        tr_detail::append_element_bits(out, tr_detail::element_at(a, i));
    }
    return out;
}

// A common_ref<T> wrapper: unwrap to the underlying value's bytes (never the
// wrapper pointer's bytes!).
template<typename T>
inline std::string transfer_bits(const common_ref<T>& v) {
    if constexpr (common_ref<T>::uses_memcpy) {
        const T val = v._load();
        return transfer_bits(val);
    } else {
        return transfer_bits(*v._ptr);
    }
}

// A SCALAR: its own storage — the one case where the C++ object IS the value.
template<typename T, std::enable_if_t<
    !is_fstring_like<std::decay_t<T>>::value
    && !is_common_ref<std::decay_t<T>>::value
    && !std::is_same_v<std::decay_t<T>, std::string>
    && !std::is_array_v<T>
    && !tr_detail::is_array_value<std::decay_t<T>>::value, int> = 0>
inline std::string transfer_bits(const T& v) {
    return std::string(reinterpret_cast<const char*>(&v), sizeof(T));
}

// ── (2) the RESULT, keyed on MOLD's type and shape ────────────

// MOLD is a CHARACTER of COMPILE-TIME length: the result is that CHARACTER,
// holding SOURCE's bits.
template<typename T, std::size_t N>
inline fstring<N> transfer(const T& src, const fstring<N>& /*mold*/) {
    const std::string bits = transfer_bits(src);
    fstring<N> result;
    const std::size_t copy_n = bits.size() < N ? bits.size() : N;
    if (copy_n) std::memcpy(result.data(), bits.data(), copy_n);
    return result;
}

// MOLD is a CHARACTER of RUN-TIME length — an assumed-length dummy
// (``fstring_view``), a deferred-length variable (``fstring_dyn``), the
// adopted-length descriptor, or a CHARACTER VALUE (``std::string``, which is
// how this runtime spells TRIM/ADJUSTL/REPEAT results and any
// concatenation).  The result has MOLD's length, so it must be an OWNING
// runtime-length string: returning the MOLD's own view type would rebind the
// mold instead of filling it (measured: gap_dg_transfer_simplify_8's
// ``a = transfer('Sample#2', a)`` on a ``character(len=*)`` dummy).
//
// ``std::string`` is part of that class, not of the scalar arm below: F2018
// 16.9.204 gives the result the TYPE AND TYPE PARAMETERS OF MOLD, and a
// CHARACTER value's type parameters are its length — a character, not the
// smallest integer that fits its bytes.  Leaving it out matched no overload
// at all (measured: gap_dg_achar_4's
// ``transfer(merge(achar(...),...), repeat("x", len(string)))``, "no matching
// function for call to 'transfer(arr<fstring<1>,1>, std::string)'").
template<typename T, typename M, std::enable_if_t<
    std::is_same_v<std::decay_t<M>, fstring_view>
    || std::is_same_v<std::decay_t<M>, fstring_dyn>
    || std::is_same_v<std::decay_t<M>, fortran_char>
    || std::is_same_v<std::decay_t<M>, std::string>, int> = 0>
inline fstring_dyn transfer(const T& src, const M& mold) {
    fstring_dyn result(mold.size());
    const std::string bits = transfer_bits(src);
    result.assign(bits.data(), bits.size());
    return result;
}

// An ARRAY VALUE as MOLD: the result is the rank-one array of MOLD's element
// type (F2018 16.9.204).  This is ONE arm for every array spelling — owning
// ``arr``, inline ``farrs``, the native descriptor, a pointer array, a
// section view — because the question it answers is MOLD's ELEMENT, which
// every one of them states through its own element pointer.
template<typename T, typename M, std::enable_if_t<
    tr_detail::is_array_value<std::decay_t<M>>::value
    && !std::is_void_v<typename tr_detail::mold_elem<
        std::decay_t<M>>::type>, int> = 0,
    typename E = typename tr_detail::mold_elem<std::decay_t<M>>::type>
inline arr<E, 1> transfer(const T& src, const M& mold) {
    return tr_detail::make_array_result<E>(transfer_bits(src), mold, -1);
}
template<typename T, typename M, typename S, std::enable_if_t<
    tr_detail::is_array_value<std::decay_t<M>>::value
    && std::is_integral_v<S>
    && !std::is_void_v<typename tr_detail::mold_elem<
        std::decay_t<M>>::type>, int> = 0,
    typename E = typename tr_detail::mold_elem<std::decay_t<M>>::type>
inline arr<E, 1> transfer(const T& src, const M& mold, S size) {
    return tr_detail::make_array_result<E>(transfer_bits(src), mold,
                                           static_cast<long long>(size));
}

// The same with an explicit SIZE: a rank-one array of MOLD's CHARACTER
// (F2018 16.9.204 — with SIZE the result is always an array).
template<typename T, std::size_t N, typename S, std::enable_if_t<
    std::is_integral_v<S>, int> = 0>
inline arr<fstring<N>, 1> transfer(const T& src, const fstring<N>& mold,
                                   S size) {
    return tr_detail::make_array_result<fstring<N>>(
        transfer_bits(src), mold, static_cast<long long>(size));
}

template<typename T, typename M, typename S, std::enable_if_t<
    (std::is_same_v<std::decay_t<M>, fstring_view>
     || std::is_same_v<std::decay_t<M>, fstring_dyn>
     || std::is_same_v<std::decay_t<M>, fortran_char>
     || std::is_same_v<std::decay_t<M>, std::string>)
    && std::is_integral_v<S>, int> = 0>
inline arr<fstring_dyn, 1> transfer(const T& src, const M& mold, S size) {
    return tr_detail::make_array_result<fstring_dyn>(
        transfer_bits(src), mold, static_cast<long long>(size));
}

// MOLD is a CHARACTER LITERAL: ``character(len=M-1)``, so the result is that
// many characters holding SOURCE's bits.
template<typename T, std::size_t M>
inline fstring<(M > 0 ? M - 1 : 0)> transfer(const T& src,
                                             const char (& /*mold*/)[M]) {
    using R = fstring<(M > 0 ? M - 1 : 0)>;
    const std::string bits = transfer_bits(src);
    R result;
    const std::size_t copy_n = bits.size() < result.size()
        ? bits.size() : result.size();
    if (copy_n) std::memcpy(result.data(), bits.data(), copy_n);
    return result;
}

// MOLD is a CHARACTER SECTION — a CHARACTER whose LEN is a RUN-TIME value.
// The result is the runtime's dynamic-width string, as before.
template<typename T, typename S>
inline std::string transfer(const T& src, const substr_proxy<S>& mold) {
    std::string r(mold.size(), '\0');
    const std::string bits = transfer_bits(src);
    const std::size_t copy_n = bits.size() < r.size() ? bits.size() : r.size();
    if (copy_n) std::memcpy(&r[0], bits.data(), copy_n);
    return r;
}

// SIZE present, CHARACTER-LITERAL mold: a rank-one array of that CHARACTER.
template<typename T, std::size_t M, typename S, std::enable_if_t<
    std::is_integral_v<S>, int> = 0>
inline arr<fstring<(M > 0 ? M - 1 : 0)>, 1>
transfer(const T& src, const char (&mold)[M], S size) {
    return tr_detail::make_array_result<fstring<(M > 0 ? M - 1 : 0)>>(
        transfer_bits(src), mold, static_cast<long long>(size));
}

// SIZE present, CHARACTER-SECTION mold: as above, one element per SIZE.
template<typename T, typename P, typename S, std::enable_if_t<
    std::is_integral_v<S>, int> = 0>
inline arr<char, 1> transfer(const T& src, const substr_proxy<P>& /*mold*/,
                             S size) {
    return tr_detail::make_array_result<char>(transfer_bits(src), char{},
                                              static_cast<long long>(size));
}

// MOLD is a common_ref<U>: unwrap MOLD to U so transfer produces U / arr<U,1>,
// never common_ref<U>.
template<typename T, typename U>
inline auto transfer(const T& src, const common_ref<U>& mold) {
    if constexpr (common_ref<U>::uses_memcpy) {
        return transfer(src, mold._load());
    } else {
        return transfer(src, *mold._ptr);
    }
}
template<typename T, typename U, typename S, std::enable_if_t<
    std::is_integral_v<S>, int> = 0>
inline auto transfer(const T& src, const common_ref<U>& mold, S size) {
    if constexpr (common_ref<U>::uses_memcpy) {
        return transfer(src, mold._load(), size);
    } else {
        return transfer(src, *mold._ptr, size);
    }
}

// MOLD is a SCALAR: the result is a value of ITS type — the smallest object
// that can hold SOURCE's bits, i.e. ``min(sizeof MOLD, sizeof SOURCE)`` bytes
// copied into a zero-initialized value.
template<typename U, typename T, std::enable_if_t<
    !is_fstring_like<std::decay_t<U>>::value
    && !is_common_ref<std::decay_t<U>>::value
    && !std::is_same_v<std::decay_t<U>, std::string>
    && !std::is_array_v<U>
    && !tr_detail::is_array_value<std::decay_t<U>>::value, int> = 0>
inline U transfer(const T& src, const U& /*mold*/) {
    const std::string bits = transfer_bits(src);
    U result{};
    const std::size_t copy_n =
        bits.size() < sizeof(U) ? bits.size() : sizeof(U);
    if (copy_n) std::memcpy(&result, bits.data(), copy_n);
    return result;
}

// SIZE present with a SCALAR mold: a rank-one array of SIZE elements of its
// type (F2018 16.9.204).
template<typename U, typename T, typename S, std::enable_if_t<
    std::is_integral_v<S>
    && !is_fstring_like<std::decay_t<U>>::value
    && !is_common_ref<std::decay_t<U>>::value
    && !std::is_same_v<std::decay_t<U>, std::string>
    && !std::is_array_v<U>
    && !tr_detail::is_array_value<std::decay_t<U>>::value, int> = 0>
inline arr<U, 1> transfer(const T& src, const U& /*mold*/, S size) {
    return tr_detail::make_array_result<U>(transfer_bits(src), U{},
                                           static_cast<long long>(size));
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
template<size_t N, size_t M>
inline auto operator+(const common_ref<fstring<N>>& a,
                      const common_ref<fstring<M>>& b)
    -> decltype(static_cast<const fstring<N>&>(a) + static_cast<const fstring<M>&>(b)) {
    return static_cast<const fstring<N>&>(a) + static_cast<const fstring<M>&>(b);
}
template<size_t N, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value &&
             !is_scalar_ptr<typename std::decay<U>::type>::value>>
inline auto operator<(const common_ref<fstring<N>>& a, const U& b)
    -> decltype(static_cast<const fstring<N>&>(a) < b) {
    return static_cast<const fstring<N>&>(a) < b;
}
template<size_t N, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value &&
             !is_scalar_ptr<typename std::decay<U>::type>::value>>
inline auto operator<(const U& a, const common_ref<fstring<N>>& b)
    -> decltype(a < static_cast<const fstring<N>&>(b)) {
    return a < static_cast<const fstring<N>&>(b);
}
template<size_t N, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value &&
             !is_scalar_ptr<typename std::decay<U>::type>::value>>
inline auto operator<=(const common_ref<fstring<N>>& a, const U& b)
    -> decltype(static_cast<const fstring<N>&>(a) <= b) {
    return static_cast<const fstring<N>&>(a) <= b;
}
template<size_t N, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value &&
             !is_scalar_ptr<typename std::decay<U>::type>::value>>
inline auto operator<=(const U& a, const common_ref<fstring<N>>& b)
    -> decltype(a <= static_cast<const fstring<N>&>(b)) {
    return a <= static_cast<const fstring<N>&>(b);
}
template<size_t N, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value &&
             !is_scalar_ptr<typename std::decay<U>::type>::value>>
inline auto operator>(const common_ref<fstring<N>>& a, const U& b)
    -> decltype(static_cast<const fstring<N>&>(a) > b) {
    return static_cast<const fstring<N>&>(a) > b;
}
template<size_t N, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value &&
             !is_scalar_ptr<typename std::decay<U>::type>::value>>
inline auto operator>(const U& a, const common_ref<fstring<N>>& b)
    -> decltype(a > static_cast<const fstring<N>&>(b)) {
    return a > static_cast<const fstring<N>&>(b);
}
template<size_t N, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value &&
             !is_scalar_ptr<typename std::decay<U>::type>::value>>
inline auto operator>=(const common_ref<fstring<N>>& a, const U& b)
    -> decltype(static_cast<const fstring<N>&>(a) >= b) {
    return static_cast<const fstring<N>&>(a) >= b;
}
template<size_t N, typename U,
         typename = std::enable_if_t<
             !is_common_ref<typename std::decay<U>::type>::value &&
             !is_scalar_ptr<typename std::decay<U>::type>::value>>
inline auto operator>=(const U& a, const common_ref<fstring<N>>& b)
    -> decltype(a >= static_cast<const fstring<N>&>(b)) {
    return a >= static_cast<const fstring<N>&>(b);
}
template<size_t N, size_t M>
inline auto operator<(const common_ref<fstring<N>>& a,
                      const common_ref<fstring<M>>& b)
    -> decltype(static_cast<const fstring<N>&>(a) < static_cast<const fstring<M>&>(b)) {
    return static_cast<const fstring<N>&>(a) < static_cast<const fstring<M>&>(b);
}
template<size_t N, size_t M>
inline auto operator<=(const common_ref<fstring<N>>& a,
                       const common_ref<fstring<M>>& b)
    -> decltype(static_cast<const fstring<N>&>(a) <= static_cast<const fstring<M>&>(b)) {
    return static_cast<const fstring<N>&>(a) <= static_cast<const fstring<M>&>(b);
}
template<size_t N, size_t M>
inline auto operator>(const common_ref<fstring<N>>& a,
                      const common_ref<fstring<M>>& b)
    -> decltype(static_cast<const fstring<N>&>(a) > static_cast<const fstring<M>&>(b)) {
    return static_cast<const fstring<N>&>(a) > static_cast<const fstring<M>&>(b);
}
template<size_t N, size_t M>
inline auto operator>=(const common_ref<fstring<N>>& a,
                       const common_ref<fstring<M>>& b)
    -> decltype(static_cast<const fstring<N>&>(a) >= static_cast<const fstring<M>&>(b)) {
    return static_cast<const fstring<N>&>(a) >= static_cast<const fstring<M>&>(b);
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
    using RS = typename detail::unwrap_common_ref<std::decay_t<S>>::type;
    return f2c::ishft(static_cast<T>(i), static_cast<RS>(shift));
}
template<typename T> inline auto bit_not(common_ref<T> a) {
    return f2c::bit_not(static_cast<T>(a));
}
template<typename T, typename U> inline auto bit_and(common_ref<T> a, U b) {
    using RU = typename detail::unwrap_common_ref<std::decay_t<U>>::type;
    return f2c::bit_and(static_cast<T>(a), static_cast<RU>(b));
}
template<typename T, typename U> inline auto bit_or(common_ref<T> a, U b) {
    using RU = typename detail::unwrap_common_ref<std::decay_t<U>>::type;
    return f2c::bit_or(static_cast<T>(a), static_cast<RU>(b));
}
template<typename T, typename U> inline auto bit_xor(common_ref<T> a, U b) {
    using RU = typename detail::unwrap_common_ref<std::decay_t<U>>::type;
    return f2c::bit_xor(static_cast<T>(a), static_cast<RU>(b));
}
template<typename T, typename S> inline auto ibclr(common_ref<T> i, S pos) {
    using RS = typename detail::unwrap_common_ref<std::decay_t<S>>::type;
    return f2c::ibclr(static_cast<T>(i), static_cast<RS>(pos));
}
template<typename T, typename S> inline auto ibset(common_ref<T> i, S pos) {
    using RS = typename detail::unwrap_common_ref<std::decay_t<S>>::type;
    return f2c::ibset(static_cast<T>(i), static_cast<RS>(pos));
}
template<typename T, typename S> inline auto btest(common_ref<T> i, S pos) {
    using RS = typename detail::unwrap_common_ref<std::decay_t<S>>::type;
    return f2c::btest(static_cast<T>(i), static_cast<RS>(pos));
}
template<typename T, typename U> inline auto bit_iand(common_ref<T> a, U b) {
    using RU = typename detail::unwrap_common_ref<std::decay_t<U>>::type;
    return f2c::bit_iand(static_cast<T>(a), static_cast<RU>(b));
}
template<typename T, typename U> inline auto bit_ior(common_ref<T> a, U b) {
    using RU = typename detail::unwrap_common_ref<std::decay_t<U>>::type;
    return f2c::bit_ior(static_cast<T>(a), static_cast<RU>(b));
}
template<typename T, typename U> inline auto bit_ieor(common_ref<T> a, U b) {
    using RU = typename detail::unwrap_common_ref<std::decay_t<U>>::type;
    return f2c::bit_ieor(static_cast<T>(a), static_cast<RU>(b));
}
} // namespace f2c
