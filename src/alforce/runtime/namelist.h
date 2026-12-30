// ═══════════════════════════════════════════════════════════════
// alforce runtime — NAMELIST helpers
//
// Fortran NAMELIST provides named-group I/O. This header
// implements write and read builders that match the Fortran
// namelist format.
// ═══════════════════════════════════════════════════════════════
#pragma once
// NOTE: this header is INCLUDED BY common.h, so it must not include
// common.h back.  Every sibling in that position (fortran_string.h,
// write.h, io.h, unit_manager.h, ...) depends on common.h instead.
//
// The back-include was not merely redundant, it BROKE THE BUILD: a
// generated unit includes "runtime/common.h", which under the build's
// `-I <cpp_candidates>` resolves through `cpp_candidates/runtime` — a
// SYMLINK to src/runtime — while this header's own `#include "common.h"`
// resolved through `-I src`.  Two spellings of one file defeat
// `#pragma once`, so common.h was entered twice and every definition in
// it was redefined.  370 LAPACK units died on it:
//   error: redefinition of 'void f2c_strcpy(...)' etc., in TESTING/EIG/dget54.cpp
#include "unit_manager.h"
#include <cmath>
#include <cstdio>
#include <cstring>
#include <memory>
#include <deque>
#include <string>
#include <tuple>          // std::tuple / std::apply — see nml_derived_rows
#include <utility>        // std::forward, std::addressof
#include <cctype>
#include <type_traits>

namespace f2c {

// ═══════════════════════════════════════════════════════════════
// NAMELIST object shapes — the three questions the builders ask
//
// A namelist group may name an object of ANY intrinsic type and ANY rank
// (F2018 10.11.2).  A DERIVED-type object never reaches these builders: the
// emitter expands it into one `add` per leaf component, so what arrives here
// is a scalar or an array of an intrinsic type.  Three questions have to be
// answered for every one of them, and all three are answered STRUCTURALLY —
// from the type, never from a list of Fortran names — so a new element type
// or container takes the right path with no edit below.
//
//   * how a VALUE is spelled — quoted character text, a logical T/F, or a
//     numeric token (`_nml_kind_of`);
//   * whether the object is an ARRAY, and what its SHAPE is — asked of the
//     container itself (`_nml_is_array_v`, `_nml_rank_v`, `_nml_shape_of`),
//     so `f2c::arr<T,N>` and the inline-storage `farrs` are served by ONE
//     overload instead of one per container type;
//   * how a Fortran index maps to a storage slot — `_nml_slot_of`, derived
//     from the container's own lower bounds and extents.
// ═══════════════════════════════════════════════════════════════

// ── The VALUE forms a namelist object's elements take ──
//
// `is_f2c_logical` (common.h) is the runtime's one statement of "this type is
// a Fortran LOGICAL", and it is asked here rather than re-derived: a LOGICAL
// is neither integral nor floating in C++ (f2c_l4/f2c_l8 are wrapper structs
// with a conversion operator), so the standard type traits cannot see it and
// the value `T`/`F` is not a numeric token either.
//
// COMPLEX is a spelling of its own, not a numeric token: a value is the
// parenthesised pair `(re,im)`, read by `_nml_complex_token` and written by
// the `f2c_c8` / `f2c_c16` overloads.  Classified as `numeric`, an ARRAY of
// COMPLEX took a SECOND, incomplete decision at each site (the writer tested
// only `is_floating_point_v`, so the element fell into the integer arm; the
// reader's `_nml_value_of` has no complex conversion at all, so the value
// list ended at the first element).  This enum is the one place that answers
// "how is a value spelled", so it names the spelling itself.
enum class _nml_kind { character, logical, numeric, complex, other };

template<typename T>
struct _nml_unwrap_elem { using type = std::decay_t<T>; };
template<typename U>
struct _nml_unwrap_elem<common_ref<U>> { using type = U; };
template<typename A>
using _nml_elem_t = typename _nml_unwrap_elem<
    std::decay_t<decltype(std::declval<A&>().flat_elem(0))>>::type;

template<typename T>
constexpr _nml_kind _nml_kind_of() {
    using D = typename _nml_unwrap_elem<std::decay_t<T>>::type;
    if constexpr (is_fstring_like<D>::value) return _nml_kind::character;
    else if constexpr (is_f2c_logical<D>::value) return _nml_kind::logical;
    else if constexpr (std::is_same_v<D, f2c_c8>
                       || std::is_same_v<D, f2c_c16>) return _nml_kind::complex;
    else if constexpr (std::is_arithmetic_v<D>) return _nml_kind::numeric;
    else return _nml_kind::other;
}

// ── Is this an ARRAY-shaped namelist object, and what shape? ──
//
// The test is the shape CONTRACT every array container here implements and
// every scalar type lacks: an element accessor and a size.  Asking for the
// contract, rather than enumerating containers, is what lets `f2c::arr<T,N>`
// and `farrs` share one overload — and what keeps a scalar from matching it
// (no scalar has `flat_elem`).
template<typename A, typename = void>
struct _nml_is_array : std::false_type {};
template<typename A>
struct _nml_is_array<A, std::void_t<
    decltype(std::declval<A&>().flat_elem(0)),
    decltype(std::declval<A&>().size())>> : std::true_type {};
template<typename A>
inline constexpr bool _nml_is_array_v = _nml_is_array<A>::value;

// The container states its own RANK: `f2c::arr<T,N>` through its `dims()`
// (a `std::array<int,N>`) and `farrs` through its `rank` constant.  Both are
// what the type already exposes, so neither has to be inferred, and the
// element-type overloads below can map a Fortran subscript list of exactly
// that length back to one storage slot.  The two detections are disjoint by
// construction (neither container publishes both), and the `rank` half is
// gated on it being an integral CONSTANT so a type that happens to have a
// `rank()` member function cannot match it.
// A `dims()` whose result is not a tuple-like shape states no rank this
// trait can read.  ``f2c::ptr_array`` answers `dims()` with a plain `int`
// (its rank is the constant `_f2c_rank`, which the OTHER half below reads),
// so a test that only asks "does `dims()` exist, and what is its
// `tuple_size`" instantiates ``std::tuple_size<int>`` — an incomplete type,
// which is a HARD error rather than a SFINAE failure and stopped every
// namelist group that named a pointer array from compiling (measured:
// gap_dg_namelist_69's ``namelist /nml/ ..., ap, ...`` with
// ``integer, pointer :: ap(:)``: "incomplete type 'std::tuple_size<int>'
// used in nested name specifier").  Asking for the `value` member through
// ``void_t`` keeps the question in the immediate context, so a non-tuple
// answer falls back to the default instead of failing the build.
template<typename A, typename = void> struct _nml_rank { static constexpr int value = 1; };
template<typename A>
struct _nml_rank<A, std::void_t<decltype(
    std::tuple_size<
        std::decay_t<decltype(std::declval<const A&>().dims())>>::value)>> {
    static constexpr int value =
        (int)std::tuple_size<std::decay_t<decltype(std::declval<const A&>().dims())>>::value;
};
template<typename A, typename = void> struct _nml_rank_member { static constexpr int value = 0; };
template<typename A>
struct _nml_rank_member<A, std::enable_if_t<
    std::is_integral_v<decltype(std::decay_t<A>::rank)>>> {
    static constexpr int value = (int)std::decay_t<A>::rank;
};
template<typename A>
inline constexpr int _nml_rank_v = _nml_rank_member<A>::value > 0
    ? _nml_rank_member<A>::value : _nml_rank<A>::value;

// Extent and lower bound of dimension *d* — over the container's own
// accessors, so a rank-2 `farrs` and a rank-2 `arr` answer alike.
template<typename A>
inline int _nml_extent(const A& a, int d) { return (int)a.extent(d); }
template<typename A>
inline int _nml_lbound(const A& a, int d) { return (int)a.lbound(d); }

// Fortran subscript list (1-based, one entry per dimension, in the order the
// source wrote them) → storage slot, or -1 when the designator lies outside
// the object.
//
// Column-major, exactly as the container lays its elements out: dimension 0
// varies fastest, so the multiplier of dimension d is the product of the
// extents of every dimension below it.
template<typename A>
inline int _nml_slot_of(const A& a, const int* idx, int n) {
    const int rank = _nml_rank_v<A>;
    if (n != rank) return -1;              // not a whole-element designator
    int slot = 0, stride = 1;
    for (int d = 0; d < rank; ++d) {
        const int lo = _nml_lbound(a, d), ext = _nml_extent(a, d);
        if (idx[d] < lo || idx[d] > lo + ext - 1) return -1;
        slot += (idx[d] - lo) * stride;
        stride *= ext;
    }
    return slot;
}

// ── An ARRAY of a derived type, as a namelist object ────────────
//
// F2018 12.6.4.8: a namelist group member of derived type contributes its
// COMPONENTS, and an array of a derived type contributes every ELEMENT's
// components in array element order — each under its own designator
// (``X9(1)%C1``), because that is the name the group's data lines use.
//
// That rule does not depend on the shape being known when the group is
// built, but ENUMERATING the elements does: the emitter can only write one
// ``add`` per element when the extents are constants, and an ALLOCATABLE,
// a POINTER, an assumed-shape dummy and an explicit-shape one whose bound
// is a variable all state their extent at run time.  Spelled as "expand it
// when the extent is constant, otherwise hand the whole object to the
// builder", the two halves disagreed with the rule: the object form is one
// the builders REFUSE (a namelist knows only intrinsic values), and an
// allocatable's ``0`` extent placeholder was read as "zero elements", so
// the member vanished from the group without a diagnostic (measured:
// gap_dg_namelist_69's ``type(t), allocatable :: h(:)`` in a group, and
// ``type(t), pointer :: j(:)``, whose designators the emitter had to build
// from a shape it did not have).
//
// So the enumeration moves to where the shape IS: the container.  A group
// member of this shape is handed to the builder as a bundle — the array
// plus one named accessor per component — and the builder walks it with the
// container's own ``size()``/``extent()``/``lbound()``.  The designators it
// builds are byte-for-byte the ones the constant-extent case used, so
// ``write`` followed by ``read`` stays symmetric on both paths.
template<typename Acc, typename... Subs>
struct nml_member {
    std::string name;   //: the component's Fortran designator part, e.g. "c1"
    Acc acc;            //: ``[](auto& _e) -> auto& { return _e.c1; }``
    //: The member list of a component that is ITSELF of a derived type, and
    //: empty for a leaf.  A derived-type component is not a value a namelist
    //: can state (F2018 12.6.4.8 expands it into ITS components), and when
    //: it is an ARRAY the expansion is a LOOP over that container's own
    //: extent — so the structure has to travel with the member rather than
    //: being flattened into the designator here.
    std::tuple<Subs...> subs;
};

// ``nml_member_of("c1", <accessor>)`` — see ``nml_member``.  The trailing
// sub-members make the same spelling state a derived-type component: the
// accessor reads it, the subs describe what is below it.
template<typename Acc, typename... Subs>
inline nml_member<std::decay_t<Acc>, Subs...> nml_member_of(
        const char* name, Acc&& acc, Subs... subs) {
    return nml_member<std::decay_t<Acc>, Subs...>{
        std::string(name), std::forward<Acc>(acc),
        std::tuple<Subs...>(subs...)};
}

// The designator of element *slot* of *a*: ``name(1)`` / ``name(1,2)``.
//
// Indices are FORTRAN indices, so each is the container's own lower bound
// plus the offset in that dimension — the same arithmetic ``_nml_slot_of``
// does in the other direction, read from the same two accessors.  A rank-0
// answer cannot arise: this is only built for an array member.
template<typename A>
inline std::string _nml_element_designator_suffix(const A& a, int slot) {
    const int rank = _nml_rank_v<A>;
    std::string d("(");
    int rem = slot;
    for (int k = 0; k < rank; ++k) {
        const int ext = _nml_extent(a, k);
        const int rel = ext > 0 ? rem % ext : 0;
        if (ext > 0) rem /= ext;
        if (k) d += ',';
        d += std::to_string(_nml_lbound(a, k) + rel);
    }
    d += ')';
    return d;
}

// The designator of element *slot* of *a*: ``name(1)`` / ``name(1,2)``.
// The subscript list is ``_nml_element_designator_suffix``'s — one rule, so a
// nested walk (which joins the member path and the suffix itself) cannot
// spell the subscripts differently from the top-level one.
template<typename A>
inline std::string _nml_element_designator(const A& a, const char* name,
                                           int slot) {
    return std::string(name) + _nml_element_designator_suffix(a, slot);
}

// ── The MEMBER walk: leaves now, derived components one level down ──────
//
// F2018 12.6.4.8 states the expansion recursively: a derived-type component
// contributes ITS components, and an array component contributes every
// element's, each under that element's own designator.  A member that carries
// sub-members is one such component; a member with none is a leaf the builder
// has an ``add`` for, and that is the only kind that reaches ``f``.
//
// The SUB-MEMBERS are a compile-time tuple, so which of the two a member is
// is a compile-time fact — a leaf's empty tuple is not something to test at
// run time.
template<typename E, typename M, typename F>
inline void _nml_visit_member(const std::string& base, E&& e, const M& m,
                              F&& f) {
    if constexpr (std::tuple_size_v<decltype(m.subs)> == 0) {
        f(base + "%" + m.name, m.acc(e));
    } else {
        auto&& v = m.acc(e);
        const std::string d = base + "%" + m.name;
        const int n = static_cast<int>(v.size());
        for (int i = 0; i < n; ++i) {
            // Each element is named by ITS OWN subscripts, from the
            // container's lower bounds — the same arithmetic, and the same
            // helper, the enclosing walk uses for its own elements.
            const std::string el =
                d + _nml_element_designator_suffix(v, i);
            auto&& ei = v.flat_elem(i);
            std::apply([&](const auto&... s) {
                (_nml_visit_member(el, ei, s, f), ...);
            }, m.subs);
        }
    }
}

// An array of a derived type as ONE namelist object.  *A* may be const: the
// write path only reads.
template<typename A, typename... Ms>
struct nml_derived_rows {
    A* arr;
    std::tuple<Ms...> members;

    int size() const { return (int)arr->size(); }

    // Visit every ELEMENT's every component, in array element order and, per
    // element, in component order — the order the group's data states them
    // (F2018 12.6.4.8).  *f* takes ``(const std::string& designator, Ref)``.
    template<typename F>
    void each(const char* varname, F&& f) const {
        const int n = size();
        for (int i = 0; i < n; ++i) {
            const std::string base = _nml_element_designator(*arr, varname, i);
            auto&& e = arr->flat_elem(i);
            std::apply([&](const Ms&... m) {
                (_nml_visit_member(base, e, m, f), ...);
            }, members);
        }
    }
};

// The array is taken by forwarding reference and its address kept, which is
// valid for the enclosing full expression — exactly the lifetime
// ``part_ref_rows_of`` relies on for the same reason (an array-valued
// expression may be a temporary).
template<typename A, typename... Ms>
inline nml_derived_rows<std::remove_reference_t<A>, Ms...> nml_rows(
        A&& arr, Ms... members) {
    return nml_derived_rows<std::remove_reference_t<A>, Ms...>{
        std::addressof(arr), std::tuple<Ms...>(members...)};
}

// ── NAMELIST Write ──────────────────────────────────────────────
//
// Usage:
//   f2c::write_namelist(unit, "input")
//       .add("n_iter", n_iter)
//       .add("tolerance", tolerance);
//
// ── How gfortran spells a namelist VALUE ──
//
// Namelist output is a fixed layout, not the list-directed one: every value
// is written into a field whose width comes from the TYPE, and an INTEGER is
// LEFT-justified in it.  Measured on gfortran 15.2 (one object per group, so
// nothing else can be responsible for the text):
//
//   I4 = 123        → ` I4=123        ,`   field 11 = digits(INTEGER(4))+1
//   I1 = 7          → ` I1=7   ,`          field  4 = digits(INTEGER(1))+1
//   I8 = 123…       → ` I8=123…       ,`   field 20 = digits(INTEGER(8))+1
//
// where digits(kind) is the standard's decimal digit count for that kind
// (F2018 16.4: 3, 5, 10, 19).  The trailing comma is the value separator and
// the record always begins with one blank before the object name.
// The INTEGER field a namelist value occupies.  F2018 12.6.4.8 leaves the
// value's layout to the processor, so the authority here is each reference
// compiler's OWN output, measured byte for byte:
//
//   gfortran:  ` I= 123        ,`   — LEFT-justified, field 11 wide
//   ifort:     ` I       =           0,` and ` N=         123/`
//                                   — RIGHT-justified in 12, the `=` glued
//                                     to the name's own 8-column pad
//
// The ifort form was previously claimed to have "no comma"; its reference
// writes one after every item but the last, so that was wrong too.
static inline std::string _nml_int_text(long long v, int width) {
    std::string s = std::to_string(v);
#ifdef F2C_ABI_IFORT
    if ((int)s.size() < width) {
        std::string p((std::size_t)(width - (int)s.size()), ' ');
        s = p + s;              // right-justified: the value fills the field
    }
#else
    if ((int)s.size() < width)
        s.append((std::size_t)(width - (int)s.size()), ' ');
#endif
    return s;
}

// The INTEGER field width gfortran uses for a namelist value of this C++
// width: the largest decimal value of the Fortran kind, plus its sign.
template<typename T>
inline int _nml_int_width() {
#ifdef F2C_ABI_IFORT
    // ifort's INTEGER field is WIDER than the decimal width of the kind's
    // largest value, and how much wider is a measured fact per kind:
    //
    //   [&STUFF N=                     1,B=  -1234567890123456789,...]
    //     integer(8)  → 22 columns (21 blanks + a 1-digit value, and
    //                   2 blanks + a 20-character negative value)
    //     integer(4)  → 12 columns (9 blanks + "123")
    //
    // This used to be a flat 12 for EVERY width, measured on a 4-byte object
    // only.  Under -i8 a namelist INTEGER is 8 bytes, so its field is 22 —
    // ten columns wider than the constant said — and the value was pushed
    // past the end of a 30-character internal record (measured:
    // gap_dg_namelist_53, whose `write(line,nml=stuff)` truncated `12` out
    // of `123`).  The gfortran branch below keeps its own table: its 4-byte
    // field is 11, so the two processors do NOT share one rule here and the
    // numbers stay where each was measured.
    switch (sizeof(T)) {
        case 1:  return 4;    // INTEGER(1): -128..127        → 3 digits + sign
        case 2:  return 6;    // INTEGER(2): -32768..32767    → 5 digits + sign
        case 8:  return 22;   // INTEGER(8): measured (see above)
        default: return 12;   // INTEGER(4): 10 digits + sign
    }
#else
    switch (sizeof(T)) {
        case 1:  return 4;    // INTEGER(1): -128..127        → 3 digits + sign
        case 2:  return 6;    // INTEGER(2): -32768..32767    → 5 digits + sign
        case 8:  return 20;   // INTEGER(8): 19 digits + sign
        default: return 11;   // INTEGER(4): 10 digits + sign
    }
#endif
}

// The REAL field gfortran writes in a namelist value.  Unlike the INTEGER
// field it is RIGHT-justified in a field of 16 and always followed by the
// value separator, so a record reads ` A=  1.00000000    ,` — one blank
// before the name, then 16 columns, then the comma.
//
// The value spelling is G editing at 9 significant digits (F2018 13.7.2.3.3):
// an effective width of 16 leaves no room for the E form's exponent, so
// gfortran switches to it exactly when the plain form cannot fit, which is
// |x| >= 1e9 or 0 < |x| < 0.1.  The decimal count follows from the same 9
// digits: one is spent on the digit before the point.  The field itself is
// G editing's: a 12-column mantissa area (right-justified) and a 4-column
// exponent area that is blank in the fixed form.  Measured against gfortran
// 15.2 over the whole range, including the boundary values (9.99999972E-10,
// 1.00000000E+09, 123456792.) — this is the ONE spelling of a namelist REAL,
// for both the scalar and the array elements.
static inline std::string _nml_real_text(double value, int sig = 0) {
    char text[64];
    // SIGNIFICANT DIGITS is a function of (compiler, kind), and the four
    // reference outputs of gap_dg_namelist_31 pin all four cells:
    //
    //   gfortran REAL(4) -> `42.0000000`       (9 digits)
    //   gfortran REAL(8) -> `42.000000000000000` (17)
    //   ifort    REAL(4) -> `42.00000`          (7)
    //   ifort    REAL(8) -> `42.0000000000000`  (15)
    //
    // ``sig`` arrives from the overload that knows the C++ type, as
    // gfortran's count for that kind; a kind-only width would get one of the
    // four cells wrong (rounding a REAL(4) through ``float`` gave 6 where
    // ifort writes 7).
#ifdef F2C_ABI_IFORT
    const double x = value;
    const int sig_digits = (sig >= 15) ? 15 : 7;
#else
    const float x = (float)value;
    const int sig_digits = (sig >= 15) ? 17 : 9;
#endif
    if (x == 0.0f) {
        // Zero carries ``sig_digits - 1`` decimals in both compilers' models
        // (gfortran 9 -> 8, ifort 6/15 -> 5/14), so the count is not a
        // second constant.
        std::snprintf(text, sizeof(text), "%.*f", sig_digits - 1, 0.0);
    } else {
        const double ax = std::fabs((double)x);
        if (ax < 0.1 || ax >= 1e9) {
            std::snprintf(text, sizeof(text), "%.*E", sig_digits - 1, (double)x);
        } else {
            const int int_digits = ax >= 1.0
                ? (int)std::floor(std::log10(ax)) + 1 : 0;
            int decimals = sig_digits - int_digits;
            if (decimals < 0) decimals = 0;
            std::snprintf(text, sizeof(text), "%.*f", decimals, (double)x);
            // G editing keeps a decimal point even when no fractional digit
            // is left (`123456792.`), which the fixed form drops.
            if (decimals == 0) std::strcat(text, ".");
        }
    }
    // G editing's own FIELD layout: the mantissa is right-justified in
    // w-e-1 = 11 columns... no: 16 - 4 (exponent area) = 12 columns, and the
    // exponent occupies a fixed 4-column area after it — blank in the fixed
    // form, `E-10`/`E+09` in the exponent form.  A value written straight
    // into 16 columns put the digits one place too far right.
    std::string mantissa(text);
    std::string exponent;
    const std::size_t epos = mantissa.find('E');
    if (epos != std::string::npos) {
        exponent = mantissa.substr(epos);
        mantissa.erase(epos);
    }
#ifdef F2C_ABI_IFORT
    // ifort's REAL field is RIGHT-JUSTIFIED in the record with the blank
    // padding AFTER the value (measured: `10*42.00000       ` — 7 trailing
    // blanks — where gfortran writes the 16-column G field with the padding
    // in front).  The field width is the same 16; only the side differs, and
    // a repeat count moves the value to the left of it.
    std::string field(mantissa);
    field += exponent;
    if (field.size() < 16) field.append(16 - field.size(), ' ');
    return field;
#else
    std::string field;
    if (mantissa.size() < 12)
        field.assign(12 - mantissa.size(), ' ');
    field += mantissa;
    if (exponent.size() < 4) field.append(4 - exponent.size(), ' ');
    field += exponent;
    return field;
#endif
}

// The `(re,im)` spelling of one COMPLEX value, at the component kind's own
// precision (a COMPLEX*8 component holds 4 bytes, so printing it at a REAL*8
// precision would state digits the value never had).
static inline std::string _nml_complex_text(double re, double im, int prec) {
    char buf[128];
    std::snprintf(buf, sizeof(buf), "(%.*g,%.*g)", prec, re, prec, im);
    return std::string(buf);
}

struct namelist_write_builder {
    FILE* fp;
    //: The DELIM= in force for CHARACTER values — see ``_delimiter``.  A
    //: member rather than a lookup because the builder is handed a FILE*,
    //: and the CALLER (``write_namelist``) is the one that knows the unit.
    char delim = '"';
    //: How many items this object has put on the CURRENT record, the object
    //: NAME counting as one.  The layout wraps a value list after it passes
    //: five (see ``_end_item``); the count restarts with every object.
    int num = 1;
    //: Whether this group has already written an object (ifort's separator is
    //: written before each object but the first).
    bool any_object = false;
    //: The destination is an INTERNAL file, whose record layout differs from
    //: an external one on both references (see the constructor and
    //: ``_begin_object``).  A member rather than a constructor parameter
    //: because every later emission decision needs it.
    bool to_internal = false;
    //: The connection is FORM='UNFORMATTED', which a namelist group cannot be
    //: written to (F2018 12.6.4.8: namelist formatting is defined for a
    //: formatted connection only).  Nothing is written and the condition is
    //: reported through IOSTAT=/IOMSG=, the same way gfortran reports it.
    bool bad_form = false;
    iostat_var iostat_ptr;
    iomsg_var iomsg_ptr;

    namelist_write_builder(FILE* f, const char* gname, char d = '"',
                           bool internal = false, bool unformatted = false)
        : fp(f), delim(d), to_internal(internal), bad_form(unformatted) {
        if (bad_form) return;
        std::string gn = gname;
        for (auto& c : gn) c = toupper((unsigned char)c);
        // The group's OWN record begins with `&NAME`; only an Internal file
        // states the leading blank that a formatted record otherwise carries
        // (gfortran writes `&FOO` to a unit and ` &FOO` into a CHARACTER
        // object).  The leading blank used to be unconditional, which made
        // the first record of every external group ` &FOO` — a byte the
        // caller can see with `read(unit,'(a)')` (measured:
        // gap_dg_namelist_38).
        // The record's LEADING BLANK is a compiler ABI difference, not a
        // preference: gfortran writes `&FOO` to a unit and ` &FOO` into a
        // CHARACTER object, while ifort blanks the record whatever the
        // target is.  ``F2C_ABI_IFORT`` is this runtime's existing spelling
        // for "the reference compiler's output layout differs here" (the
        // descriptor header uses it the same way); the gfortran form stays
        // the default, so no gfortran-side byte moves.
        // Whether the record carries a leading blank is a layout the
        // standard leaves to the processor (F2018 12.6.4.8), and the two
        // references answer it OPPOSITELY — measured:
        //   gfortran: internal ` &FOO`   external `&FOO`   (gap_dg_namelist_38)
        //   ifort:    internal `&FOO`    external ` &FOO`  (namelist_53, dec_type_print)
#ifdef F2C_ABI_IFORT
        if (!to_internal) std::fputc(' ', fp);
#else
        if (to_internal) std::fputc(' ', fp);
#endif
        std::fprintf(fp, "&%s", gn.c_str());
    }

    ~namelist_write_builder() {
        if (bad_form) {
            // gfortran's own IOSTAT and IOMSG for this condition (measured on
            // gfortran 15.2: 5001 and exactly this text).
            iostat_ptr.assign(5001);
            iomsg_ptr.assign(
                "Namelist formatting for unit connected with FORM='UNFORMATTED'");
            return;
        }
        // Each object opened its record with a newline, so this one ends the
        // last object's record and writes the group terminator.  An INTERNAL
        // file's terminator is glued to the last value instead, and ifort
        // pads the result to the record's width (measured:
        // ` &STUFF N=         123/        `, while an external group writes
        // the ` /` on a line of its own).
#ifdef F2C_ABI_IFORT
        // ifort's INTERNAL group ends on the value's own record; its external
        // groups use the ` /` record like gfortran's.
        if (to_internal) std::fputc('/', fp);
        else             std::fprintf(fp, "\n /\n");
#else
        std::fprintf(fp, "\n /\n");
#endif
        std::fflush(fp);
        iostat_ptr.assign(0);
    }

    namelist_write_builder(const namelist_write_builder&) = delete;
    namelist_write_builder& operator=(const namelist_write_builder&) = delete;

    template<typename T>
    namelist_write_builder& iostat(T&& v) {
        iostat_ptr.bind(v);
        return *this;
    }
    template<typename T>
    namelist_write_builder& iomsg(T&& v) {
        iomsg_ptr.bind(v);
        return *this;
    }

    // Start one object's output: its own record, one leading blank, the name
    // up to date, and the separator after it.
    void _begin_object(const char* varname) {
        std::string vn = varname;
        for (auto& c : vn) c = toupper((unsigned char)c);
#ifdef F2C_ABI_IFORT
        // ifort pads the name to a fixed column before the '=' (measured:
        // ` Y       = 10*42.00000       ` for one object).  gfortran writes
        // ` Y=` with no padding, so this is the compiler's layout.
        //
        // The separator goes BEFORE each object but the first: ifort writes
        // ` I       =           0,` / ` J       =           1,` / ` K       =           2`
        // — between values, never trailing — which ``_end_item`` cannot
        // express because it does not know whether another object follows.
        if (any_object) std::fputc(',', fp);
        any_object = true;
        // The 8-column name pad is the layout of an EXTERNAL record only: an
        // internal file's group is written compactly.
        //   external: ` I       =           0,`        (dec_type_print)
        //   internal: ` &STUFF N=         123/`        (namelist_53)
        if (to_internal) {
            // NO leading blank on the object line for an internal file.  The
            // internal record is assembled by joining this builder's lines
            // with one blank (``_nml_internal::place``), so a leading blank
            // here became a SECOND one: measured `&STUFF  N=` where the
            // reference writes `&STUFF N=` (gap_dg_namelist_53).  The
            // gfortran branch keeps its blank — its reference record does
            // carry two.
            std::fprintf(fp, "\n%s=", vn.c_str());
        } else {
            std::fprintf(fp, "\n %-8s=", vn.c_str());
        }
#else
        std::fprintf(fp, "\n %s=", vn.c_str());
#endif
        num = 1;
    }

    // The separator that follows ONE value, and the line wrap.
    //
    // A value is followed by the value separator — except an UNDELIMITED
    // CHARACTER value, whose fixed-width padding is the separator already
    // (F2018 12.5.6.8: with DELIM='NONE' the value states its own width).
    // Once the record carries more than five items the list continues on the
    // next record, which begins with one blank; there the undelimited
    // CHARACTER form does get its comma, because a blank record boundary has
    // to be distinguishable from the value's own padding.  Both halves are
    // gfortran's `nml_write_obj` verbatim, down to the second comma it writes
    // when DELIM='NONE' (measured: `i=1,...,5          ,,` under DELIM='NONE').
    void _end_item(bool character, bool more_in_object = true) {
        (void)more_in_object;
#ifdef F2C_ABI_IFORT
        // ifort separates namelist values but writes NO trailing separator:
        // ` I       =           0,` / ` J       =           1,` / ` K       =           2`
        // for a three-object group, and ` Y       = 10*42.00000       ` for a
        // one-object group (both measured).  Emitting it AFTER each value
        // cannot express that, so for the LAST value of an object the
        // separator is written BEFORE the next object instead (see
        // ``_begin_object``).
        //
        // WITHIN one object, however, the elements ARE separated by commas —
        // measured on ifort 2021.4, one array per group:
        //   ` V       =           1,           2,           3,`
        //   ` W       = (5.0…,6.0…), (7.0…,8.0…)`
        // The first is a trailing comma (the object is not last), the second
        // has one between its two elements and none after the second.
        //
        // Omitting them all wrote `W=(5,6)(7,8)`: the reader splits on
        // commas, so the second element was absorbed into the first and
        // reading the group back lost it (measured: gap_dg_namelist_16/17/95,
        // where the C++ round trip answered `(8,0)` for `(7,8)`).
        (void)character;
        if (more_in_object) std::fputc(',', fp);
#else
        if (!character || _delimiter() != '\0') std::fputc(',', fp);
#endif
        if (num > 5) {
            num = 0;
            if (_delimiter() == '\0') std::fputc(',', fp);
            std::fputc('\n', fp);
            std::fputc(' ', fp);
        }
    }

    // One value, preceded by its repeat count when the list stated one.
    //
    // The count is written as ` r*` and it REPLACES the value's leading
    // blanks, which move to the end of the field: gfortran suppresses the
    // value's leading blank and pads after it instead, so
    // `z= 10*42.0000000      ,` keeps the same 16-column field the single
    // value `z=  42.0000000    ,` uses (measured: gap_dg_namelist_31).
    void _put_value(const std::string& text, int rep, bool character) {
        if (rep > 1) {
            std::fprintf(fp, " %d*", rep);
            if (!character) {
                std::size_t b = 0;
                while (b < text.size() && text[b] == ' ') ++b;
                std::string moved = text.substr(b);
                moved.append(b, ' ');
                std::fputs(moved.c_str(), fp);
                return;
            }
        }
        std::fputs(text.c_str(), fp);
    }

    // Integer write — left-justified in the kind's field (see above).  The
    // value is written at ITS OWN width: the old form went through
    // ``(int)``, which truncated an INTEGER(8) object.
    template<typename T,
        typename std::enable_if<std::is_integral<T>::value, int>::type = 0>
    namelist_write_builder& add(const char* varname, T value) {
        if (bad_form) return *this;
        _begin_object(varname);
        _put_value(_nml_int_text((long long)value, _nml_int_width<T>()), 1,
                   false);
        ++num;
        _end_item(false, false);
        return *this;
    }

    // Float/double write
    template<typename T,
        typename std::enable_if<std::is_floating_point<T>::value, int>::type = 0>
    namelist_write_builder& add(const char* varname, T value) {
        if (bad_form) return *this;
        _begin_object(varname);
        // Significant digits follow the VALUE's own precision: 6 for a
        // REAL(4), 15 for a REAL(8) (ifort's namelist spelling — see
        // ``_nml_real_text``).  Read from ``sizeof(T)``, which IS the kind
        // the declaration selected, so no second table can disagree.
        _put_value(_nml_real_text((double)value,
                                  sizeof(T) >= 8 ? 17 : 9), 1, false);
        ++num;
        _end_item(false, false);
        return *this;
    }

    //: The DELIMITER a CHARACTER value is written in, or '\0' for none.
    //
    // NAMELIST output states a CHARACTER object at its FULL declared width
    // (F2018 12.6.4.8), so the blanks that pad a short value are part of the
    // value — and without a delimiter they are indistinguishable from the
    // record's own spacing.  A value that is entirely blanks then reads back
    // as no value at all (measured: gap_dg_namelist_56 writes
    // ``character(5) :: str(4)`` whose last element is blank, and its own
    // read left that element untouched).
    //
    // WHICH delimiter is the open connection's DELIM= (F2018 12.5.6.8),
    // exactly as list-directed output reads it — ``write.h`` already answers
    // that question for ``fstring`` this way, and reading the same setting
    // here is what keeps the two output paths agreeing.  The default is the
    // standard's (QUOTE when DELIM= was not stated), ``DELIM='NONE'`` states
    // it explicitly and is honoured, and a delimiter occurring INSIDE the
    // value is doubled (12.5.6.8: "the delimiter character is doubled").
    char _delimiter() const { return delim; }

    // The one spelling of a CHARACTER namelist value: its own characters, at
    // their own width, inside the connection's delimiter with any occurrence
    // of that delimiter doubled.
    std::string _delimited(const char* data, std::size_t len) const {
        const char q = _delimiter();
        if (q == '\0') return std::string(data, len);
        std::string out(1, q);
        for (std::size_t i = 0; i < len; ++i) {
            if (data[i] == q) out.push_back(q);
            out.push_back(data[i]);
        }
        out.push_back(q);
        return out;
    }

    // fstring write (character variable)
    template<size_t N>
    namelist_write_builder& add(const char* varname, const f2c::fstring<N>& value) {
        if (bad_form) return *this;
        _begin_object(varname);
        _put_value(_delimited(value.data(), N), 1, true);
        ++num;
        _end_item(true, false);
        return *this;
    }

    // const char* write
    namelist_write_builder& add(const char* varname, const char* value) {
        if (bad_form) return *this;
        _begin_object(varname);
        _put_value(value, 1, true);
        ++num;
        _end_item(true, false);
        return *this;
    }

    // ── SCALAR POINTER / ALLOCATABLE (``f2c::scalar_ptr<T>``) ────────
    //
    // A POINTER or ALLOCATABLE object in a namelist group transfers its
    // TARGET (F2018 12.6.4.4: the group names the object; a pointer's value
    // is the object it designates).  The generated code passes the object it
    // declared, which for these two attributes IS the descriptor — the same
    // thing list-directed WRITE does, and ``write.h`` answers it with
    // explicit ``scalar_ptr`` overloads for exactly that reason.  Without
    // one here the descriptor reached the scalar overloads (integrating
    // neither) and the group did not compile (measured:
    // gap_dg_namelist_69's ``namelist /nml/ a, b, ..., bp``).
    template<typename T>
    namelist_write_builder& add(const char* varname,
                                const scalar_ptr<T>& value) {
        return add(varname, static_cast<const T&>(value));
    }

    template<typename T>
    namelist_write_builder& add(const char* varname,
                                const common_ref<T>& value) {
        return add(varname, static_cast<const T&>(value));
    }

    // Logical (f2c_l4 / f2c_l8) — written as Fortran writes it: `T` or `F`.
    //
    // A LOGICAL is a namelist object like any other, and it is neither
    // integral nor floating in C++ — the runtime's LOGICAL types are wrapper
    // structs — so neither scalar overload above can serve it.  The spelling
    // is the one a namelist reader accepts, which is what makes a group that
    // was written able to be read back.
    template<typename T,
        typename std::enable_if<is_f2c_logical<T>::value, int>::type = 0>
    namelist_write_builder& add(const char* varname, T value) {
        if (bad_form) return *this;
        _begin_object(varname);
        std::fputc(' ', fp);          // the first value of a logical list
        _put_value(static_cast<bool>(value) ? "T" : "F", 1, false);
        ++num;
        _end_item(false, false);
        return *this;
    }

    // Complex write (f2c_c8 / f2c_c16) — `(re,im)`, the form a Fortran list
    // reads back.  COMPLEX is an intrinsic type a namelist group may name
    // (F2018 10.11.2), and like LOGICAL it is neither integral nor floating
    // in C++, so neither scalar overload above can serve it.  A COMPLEX value
    // counts as TWO items on the record (the pair is two numbers), which is
    // how gfortran's own counter treats it.
    namelist_write_builder& add(const char* varname, f2c_c8 value) {
        if (bad_form) return *this;
        _begin_object(varname);
        std::fputc(' ', fp);
        _put_value(_nml_complex_text((double)value.r, (double)value.i, 7), 1,
                   false);
        num += 2;
        _end_item(false, false);
        return *this;
    }

    // ── ARRAY.  `namelist /g/ x` with `integer :: x(4)` and with
    // `character(5) :: s(4)` alike: the shape comes from the container (see
    // `_nml_is_array_v`), and only how a VALUE is spelled depends on the
    // element — quoted and blank-padded for CHARACTER, `T`/`F` for LOGICAL,
    // a numeric literal otherwise.  Writing the whole object is what a
    // namelist WRITE statement means: F2018 10.11.2.8 writes the object's
    // value, and for an array that is every element in array element order.
    template<typename A,
        typename T = _nml_elem_t<A>,
        // An array of a derived type never reaches a builder: the emitter
        // expands it into one `add` per leaf component (a CHARACTER/L4/
        // numeric member each), because a namelist knows only intrinsic
        // object values.  Admitted here, the element would fall through to
        // the numeric spelling and fail INSIDE this header with a confusing
        // cast error instead of at the call site as "no matching function".
        std::enable_if_t<_nml_is_array_v<A>
                         && _nml_kind_of<T>() != _nml_kind::other, int> = 0>
    namelist_write_builder& add(const char* varname, const A& value) {
        if (bad_form) return *this;
        _begin_object(varname);
        const int n = (int)value.size();
        constexpr bool is_char =
            _nml_kind_of<T>() == _nml_kind::character;
        for (int i = 0; i < n; ) {
            // A run of IDENTICAL consecutive elements is written once with a
            // repeat count (F2018 12.6.4.8: `r*c`), and it counts as ONE item
            // for the wrap.  gfortran compares the elements byte for byte;
            // here the comparison is on the value the element spells, which
            // is what the repeat has to reproduce.
            int run = 1;
            while (i + run < n && _same_element(value, i + run - 1, i + run))
                ++run;
            const int last = i + run - 1;
            _put_value(_element_text(value, last), run, is_char);
            ++num;
            // ``more_in_object``: whether another ELEMENT of this same object
            // follows.  The ifort arm states its separator from that fact —
            // see ``_end_item``.
            _end_item(is_char, i + run < n);
            i += run;
        }
        return *this;
    }

    // ── ARRAY of a DERIVED TYPE (``nml_derived_rows``) ──────────────
    // F2018 12.6.4.8: such a member contributes every element's components,
    // each under its own designator.  The elements are enumerated by the
    // CONTAINER here, so a shape that only exists at run time (an
    // ALLOCATABLE, a POINTER, a dummy whose bound is a variable) is served
    // by the same rule the constant-extent case always was.  See
    // ``nml_derived_rows`` for why the object form this replaces could not
    // work.
    //
    // Each component is written by the overload for ITS own type, which is
    // what keeps one spelling of a value: the designator differs, the value
    // does not.
    template<typename A, typename... Ms>
    namelist_write_builder& add(const char* varname,
                                const nml_derived_rows<A, Ms...>& rows) {
        if (bad_form) return *this;
        rows.each(varname, [this](const std::string& d, const auto& v) {
            add(d.c_str(), v);
        });
        return *this;
    }

private:
    // The one spelling of ONE array element, whichever kind it is.
    template<typename A,
        typename T = _nml_elem_t<A>>
    std::string _element_text(const A& value, int i) const {
        if constexpr (_nml_kind_of<T>() == _nml_kind::character) {
            // A CHARACTER element is written padded to its OWN length and
            // nothing more: for a fixed-length element the padding IS the
            // delimiter, so a blank between them would add a character the
            // element does not have (gfortran's own `delim='none'` output for
            // `character(5) :: s(5)` is `s=mon  tue  wed  thu  fri  ,` —
            // five 5-character fields and one closing comma, not six
            // characters per field).  Every CHARACTER form this runtime has
            // answers `size()`/`data()` (fstring, fstring_dyn, substr_proxy),
            // so the width is the element's own.
            const std::size_t L = value.flat_elem(i).size();
            return _delimited(value.flat_elem(i).data(), L);
        } else if constexpr (_nml_kind_of<T>() == _nml_kind::logical) {
            return static_cast<bool>(value.flat_elem(i)) ? "T" : "F";
        } else if constexpr (_nml_kind_of<T>() == _nml_kind::complex) {
            // The `(re,im)` spelling the scalar overload writes and
            // `_nml_complex_token` reads back, at the ELEMENT's own component
            // width: a COMPLEX*8 component holds 4 bytes, so printing it at a
            // REAL*8 precision would state digits the value never had.
            const T e = static_cast<T>(value.flat_elem(i));
            if constexpr (std::is_same_v<T, f2c_c8>)
                return _nml_complex_text((double)e.r, (double)e.i, 7);
            else
                return _nml_complex_text((double)e.r, (double)e.i, 16);
        } else if constexpr (std::is_floating_point_v<T>) {
            // Same precision rule as the scalar overload: the ELEMENT type
            // states the kind, so ``sizeof(T)`` is the significant-digit
            // count's authority in both places.
            return _nml_real_text((double)static_cast<T>(value.flat_elem(i)),
                                  sizeof(T) >= 8 ? 17 : 9);
        } else {
            return _nml_int_text((long long)static_cast<T>(value.flat_elem(i)),
                                 _nml_int_width<T>());
        }
    }

    // Do two array elements spell the same value?  The repeat count states
    // that the values are equal, so the comparison is on the value, not on
    // the bytes (a CHARACTER element's padding is part of its value, so the
    // string comparison is the byte comparison for it).
    template<typename A,
        typename T = _nml_elem_t<A>>
    bool _same_element(const A& value, int a, int b) const {
        if constexpr (_nml_kind_of<T>() == _nml_kind::character)
            return _element_text(value, a) == _element_text(value, b);
        else if constexpr (_nml_kind_of<T>() == _nml_kind::complex) {
            const T x = static_cast<T>(value.flat_elem(a));
            const T y = static_cast<T>(value.flat_elem(b));
            return x.r == y.r && x.i == y.i;
        } else
            return static_cast<T>(value.flat_elem(a)) == static_cast<T>(value.flat_elem(b));
    }
};

// ── NAMELIST Read ───────────────────────────────────────────────
//
// Usage:
//   f2c::read_namelist(unit, "input")
//       .add("n_iter", n_iter)
//       .add("tolerance", tolerance)
//       .iostat(ios);
//
struct namelist_read_builder {
    FILE* fp;
    f2c_i4 error_code = 0;
    iostat_var iostat_ptr;
    //: The IOMSG= target, bound by ``iomsg``; assigned only on an error
    //: condition (see the ``iomsg`` member below).
    iomsg_var iomsg_ptr;
    //: Records read but not consumed, served by ``_next_record`` before the
    //: stream, in stream order.  Two things put one here, and both are
    //: necessary for a deck to be read at all: the group HEADER's record,
    //: whose tail may carry the first assignment (``&a x(-4:-2)= -4,-3,-2
    //: /`` — the whole assignment, not just its first element), and the
    //: record in front of which a value list stopped, because a list ends
    //: when the next record begins a new object designator (F2018 10.11.3.3)
    //: and that record belongs to the next ``add``.
    std::deque<std::string> _pending;
    //: Whether this stream contained the group's header.  It is the ONE fact
    //: that separates the two ways an ``add`` can come up empty, and they are
    //: not the same event: a NAMELIST group whose data does not mention an
    //: object leaves that object UNCHANGED and is not an error (F2018
    //: 10.11.3.2 — input is by designator, so a designator the data does not
    //: carry simply assigns nothing), whereas a group that is not in the
    //: stream at all is the "no such group" error condition.  Reporting the
    //: first as the second also poisoned every later ``add`` on the same
    //: builder, since the error is sticky.
    bool _group_found = false;
    //: The stream ran out of records.  Set by the record sources, the one
    //: place every byte this reader consumes passes through.
    bool _eof_seen = false;
    //: The group's terminator `/` was read (outside a quoted value).  F2018
    //: 10.11.3.3 ends the group there, so a stream that stops AFTER it is a
    //: complete group however abruptly the file ends; a stream that stops
    //: BEFORE it is the end-of-file condition of 12.11.5 — the fact
    //: ``was_eof`` reports and ``add`` cannot otherwise tell, because an
    //: object whose data is simply absent from a complete group is NOT an
    //: error (see ``_group_found``).
    bool _group_ended = false;
    //: A record that names a WHOLE derived-type ELEMENT — ``tracer(1) = 'DIC
    //: ', .true.`` — and how many of its values have been consumed.  F2018
    //: 12.6.4.8 lets a group's data state such an element as one assignment
    //: whose value list gives the components IN ORDER, and the builders are
    //: keyed by the components (``tracer(1)%sname``, ``tracer(1)%lini``), so
    //: that record is what those two ``add`` calls read from: the k-th one
    //: takes the k-th value.  Reset whenever a different record is seen.
    std::string _derived_record;
    int _derived_pos = 0;
    //: The value list of a whole derived-type ARRAY stated WITHOUT subscripts
    //: (``x = 3, 4, 'dd', …``), which gives every element's components in
    //: array element order (F2018 12.6.4.8) — the compact form gfortran both
    //: writes for an array and accepts on input.  It differs from
    //: ``_derived_record`` in two ways that need their own state: it spans the
    //: WHOLE array (each ``add`` takes only its own component's values), and,
    //: like any namelist value list, it may continue on the records that
    //: follow (F2018 10.11.3.3).  ``_element_off`` is the byte offset of the
    //: next unconsumed value, so the position survives between ``add`` calls
    //: without re-parsing what was already taken.
    std::string _element_base_name;
    std::string _element_record;
    std::size_t _element_off = 0;
    bool _element_open = false;

    namelist_read_builder(FILE* f, const char* gname)
        : fp(f) {
        // Skip forward to THIS group's header `&GROUP_NAME` (Fortran also
        // allows `$GROUP_NAME`; a `$` here is the group delimiter, not the
        // `$` of an alternate return).  The name is matched, not just any
        // `&`: the builder consumes the stream in deck order today, but
        // matching by name is what Fortran does and what makes a re-opened
        // stream, or a deck whose order differs from the read order, work.
        char buf[4096];
        while (fgets(buf, sizeof(buf), fp)) {
            const char* p = buf;
            while (*p == ' ' || *p == '\t') p++;
            if (*p != '&' && *p != '$') continue;
            ++p;
            const char* g = gname;
            while (*g && toupper((unsigned char)*p) == toupper((unsigned char)*g))
                ++p, ++g;
            // The name must end here: `&funits` is not `&funits_old`.
            if (*g == '\0'
                && !((*p >= 'A' && *p <= 'Z') || (*p >= 'a' && *p <= 'z')
                     || (*p >= '0' && *p <= '9') || *p == '_')) {
                // What FOLLOWS the name decides whether this is the group:
                // a separator ends it, a ';' is an input error, and anything
                // else means the name merely STARTS with ours (`&stuffx`),
                // so the search continues.  libgfortran states exactly these
                // three cases ("Non blank after namelist name not allowed"
                // for ';', and a comma for the same reason unless -std=gnu,
                // which is the default here).
                if (*p == ';') {
                    _group_found = true;
                    error_code = 5010;
                    return;
                }
                if (!(*p == '\0' || *p == '\n' || *p == '\r' || *p == ' '
                      || *p == '\t' || *p == '/' || *p == ','))
                    continue;
                // The rest of the header record is VALUE-LIST text, not part
                // of the header: `&a x(-4:-2)= -4,-3,-2 /` is one record
                // carrying the group name AND an assignment, and dropping the
                // tail made that assignment invisible to the `add` that asks
                // for `x` (the group was found, the object was not, and the
                // read reported the "no such object" error).  Whatever is on
                // this record after the name is therefore kept, not skipped.
                //
                // The TERMINATOR on that same record is not value-list text:
                // the group ends at it (F2018 10.11.3.3), so only the text
                // BEFORE it is handed on.  Keeping the terminator made the
                // value list unparseable on the last record — the assignment
                // before it was then missed and the reader went on to the
                // NEXT record, i.e. the next group — measured: the one-line
                // form ``&mynml number=42 /`` read back the following
                // group's value, and its second read then reported the END
                // condition (gap_dg_pr17285's third read).
                _group_found = true;
                {
                    std::string _tail(p);
                    const std::size_t _end = _value_list_end(_tail.c_str());
                    if (_end != std::string::npos) _tail.resize(_end);
                    if (!_tail.empty()) _pending.push_back(_tail);
                }
                _note_record(p);
                break;
            }
        }
        // A stream that ends before the header is the same end condition as
        // one that ends before the group's `/`: nothing of this group is
        // there to read.
        if (!_group_found) _eof_seen = true;
    }

    ~namelist_read_builder() {
        // An END condition is NEGATIVE (F2018 12.11.5), and it is what the
        // read reports when the stream stopped before the group's `/`: a
        // caller testing `iostat /= 0` and a caller taking END= are both
        // asking this same question.
        iostat_ptr.assign(was_eof() ? -1 : error_code);
    }

    namelist_read_builder(const namelist_read_builder&) = delete;
    namelist_read_builder& operator=(const namelist_read_builder&) = delete;

    //: Did the read run out of stream before the group's terminator?  The
    //: END= branch and the negative IOSTAT are this one fact.
    //:
    //: The answer is only knowable after the group's data has been consumed:
    //: an ``add`` stops at its own last value, so nothing looked at what
    //: follows it.  The rest of the group is therefore read here — once, and
    //: only while neither the terminator nor the end of the stream has been
    //: seen — because a group is read THROUGH its `/` (F2018 10.11.3.3) and
    //: the next READ starts after it.
    bool was_eof() {
        _drain_to_group_end();
        return _eof_seen && !_group_ended;
    }
    //: Did the read fail for a reason other than the end condition?
    bool ok() { return error_code == 0 && !was_eof(); }

    template<typename T>
    namelist_read_builder& iostat(T& v) {
        iostat_ptr.bind(v);
        return *this;
    }

    // IOMSG= on a READ (F2018 12.11.6 through 9.10.5): the message that
    // accompanies a nonzero IOSTAT.  Binding is all this side does — the
    // standard leaves the variable UNDEFINED when IOSTAT is zero, and the
    // reference compiler is observed to leave it untouched in that case
    // (measured: gfortran 15.2, an internal read that SUCCEEDS leaves a
    // pre-set IOMSG string exactly as it was), so writing on success would
    // be a behaviour the reference does not have.  The error paths below
    // assign it; a statement whose group was found and read assigns nothing.
    //
    // The WRITE builder has carried this member (with its one message) since
    // the unformatted-NAMELIST condition; the READ side had none, so a READ
    // with IOMSG= did not compile at all (measured:
    // gap_dg_namelist_59's ``read(lines,nml=cmd,iostat=ios,iomsg=message)``).
    template<typename T>
    namelist_read_builder& iomsg(T&& v) {
        iomsg_ptr.bind(v);
        return *this;
    }

    // Could this record carry an OBJECT's assignment — does it state a `=`?
    //
    // It decides whether an ``add`` that did not match the record may KEEP it
    // for the next ``add`` or must consume it.  Keeping a record that no
    // object can claim (a blank record, the group header's tail, a stray
    // word) is worse than useless: every ``add`` in turn would read it,
    // stash it again, and return — the reader would never advance past it,
    // and every object of the group would be left untouched.
    static bool _could_be_designator(const char* buf) {
        for (const char* p = buf; *p && *p != '\n'; ++p)
            if (*p == '=') return true;
        return false;
    }

    // Does this record CLOSE the namelist group?  Only `/` at the START does    // (F2018 10.11.3.3): everything a group says is written between its
    // header and that `/`, and what follows belongs to whatever is read next.
    // A `/` that terminates a VALUE LIST on the same record as data
    // (``&mynml number=42 /``) is the value list's terminator, not a record
    // that closes the group — the data on that record still has to be read.
    //
    // A comment record is NOT the end of the group and is not an object's
    // record either — it is skipped, wherever it appears.  Treating `!` as
    // the end lost every object stated after one (measured:
    // gfortran.dg/namelist_44 writes a comment between the group header and
    // `file = 'myfile'`, and the read reported "no such object").
    static bool _is_group_end(const char* buf) {
        const char* p = buf;
        while (*p == ' ' || *p == '\t' || *p == '\r') p++;
        return *p == '/';
    }

    // A comment record: `!` is the first non-blank.  Inside a CHARACTER
    // VALUE a `!` is text, not a comment, and a value never starts a record
    // — a value follows an object designator — so a record that BEGINS with
    // one is a comment.
    static bool _is_comment_line(const char* buf) {
        const char* p = buf;
        while (*p == ' ' || *p == '\t' || *p == '\r') p++;
        return *p == '!';
    }

    // A record that states no values at all — empty, or only blanks and
    // other non-printing bytes.  F2018 10.11.3.3 lets a group's records be
    // separated freely, and a record carrying no value is not the end of a
    // value list; skipping it is what keeps a group readable when its
    // records state their own terminators (measured: gap_dg_namelist_90
    // writes every record ending in CRLF, the formatted WRITE appends the
    // connection's own terminator, and the blank line left behind ended the
    // list after the first record).
    static bool _is_blank_record(const char* buf) {
        for (const char* p = buf; *p; ++p)
            if ((unsigned char)*p >= 0x21) return false;
        return true;
    }

    // The ONE record source for every ``add``.  A stashed record is served
    // first (see ``_pending``); nothing else reads the stream, so a record a
    // previous ``add`` declined to consume is still there for the next one.
    bool _next_record(char* buf, std::size_t n) {
        if (!_pending.empty()) {
            std::snprintf(buf, n, "%s", _pending.front().c_str());
            _pending.pop_front();
            _note_record(buf);
            return true;
        }
        if (fgets(buf, (int)n, fp) == nullptr) {
            _eof_seen = true;
            return false;
        }
        _note_record(buf);
        return true;
    }

    // Where this record's VALUE LIST ends: the offset of the group's
    // terminator, or ``npos`` when the record carries none (the list
    // continues on the next record).  Quoted runs are skipped — a `/` or
    // ``&end`` inside a CHARACTER value is the value's own text.
    //
    // This is the ONE statement of "the terminator is not datum", read by
    // the two places that must agree about it: the header record's tail is
    // truncated at this offset before it is handed on as value-list text,
    // and ``_record_has_group_end`` answers the same question as a bool.
    static std::size_t _value_list_end(const char* buf) {
        for (const char* p = buf; *p && *p != '\n'; ++p) {
            if (*p == '\'' || *p == '"') {
                const char q = *p++;
                while (*p && *p != q && *p != '\n') ++p;
                if (!*p || *p == '\n') break;
                continue;
            }
            if (*p == '/')
                return static_cast<std::size_t>(p - buf);
            if (*p == '&' || *p == '$') {
                const char* w = p + 1;
                if ((w[0] == 'e' || w[0] == 'E')
                        && (w[1] == 'n' || w[1] == 'N')
                        && (w[2] == 'd' || w[2] == 'D')
                        && !(std::isalnum(static_cast<unsigned char>(w[3]))
                             || w[3] == '_'))
                    return static_cast<std::size_t>(p - buf);
            }
        }
        return std::string::npos;
    }

    // Does this record state the group's terminating `/`?  A `/` inside a
    // quoted CHARACTER value is the value's own character (``'/path'``),
    // never the terminator, so the scan skips quoted runs.
    //
    // The group also ends with the ``&END`` / ``$END`` form (F2018
    // 10.11.3.3 — a namelist group's input is terminated by a slash or by
    // the namelist group terminator), which may sit on the SAME record as
    // the data — ``&mynml number=10*42 &end`` is one record in the reference
    // compiler's model and it reports IOSTAT 0 for it.  Recognising only `/`
    // left that group unterminated, so the drain ran to end-of-file and the
    // statement reported the END condition (measured: gap_dg_pr17285's
    // ``&mynml number(1:10)=10*42 &end`` read back the right values with
    // IOSTAT = -1).  The header ``&mynml`` is not a terminator: the word
    // after the sigil must be END, and it must be a whole word.
    static bool _record_has_group_end(const char* buf) {
        for (const char* p = buf; *p && *p != '\n'; ++p) {
            if (*p == '\'' || *p == '"') {
                const char q = *p++;
                while (*p && *p != q && *p != '\n') ++p;
                if (!*p || *p == '\n') break;
                continue;
            }
            if (*p == '/') return true;
            if (*p == '&' || *p == '$') {
                const char* w = p + 1;
                if ((w[0] == 'e' || w[0] == 'E')
                        && (w[1] == 'n' || w[1] == 'N')
                        && (w[2] == 'd' || w[2] == 'D')
                        && !(std::isalnum(static_cast<unsigned char>(w[3]))
                             || w[3] == '_'))
                    return true;
            }
        }
        return false;
    }

    void _note_record(const char* buf) {
        if (_record_has_group_end(buf)) _group_ended = true;
    }

    // Read the records that follow the group's last object, up to and
    // including its terminator, so ``was_eof`` can tell "the group ended"
    // from "the stream ended".  See ``was_eof``.
    //
    // The drain stops at the record BEFORE a new group's header and puts the
    // stream back where it started: that record belongs to whatever is read
    // next, and a group's data is never terminated by the next group's `&`.
    // The seek is skipped on a stream that cannot be repositioned (a pipe);
    // the record has already been read there, which is the same behaviour a
    // reader without a drain shows for an unterminated group.
    void _drain_to_group_end() {
        if (_group_ended || _eof_seen) return;
        for (;;) {
            // Only a record the FILE is about to supply can be put back; one
            // served from the queue is already out of the stream.
            const long pos = _pending.empty() ? std::ftell(fp) : -1;
            char buf[4096];
            if (!_next_record(buf, sizeof(buf))) return;   // EOF: _eof_seen
            if (_group_ended) return;                      // `/` on this record
            if (_is_blank_record(buf) || _is_comment_line(buf)) continue;
            const char* q = buf;
            while (*q == ' ' || *q == '\t') ++q;
            if (*q == '&' || *q == '$') {
                if (pos >= 0) std::fseek(fp, pos, SEEK_SET);
                return;
            }
            // Any other record is this group's data (every add has already
            // run), so it is consumed.
        }
    }

    // One record of the tail scan: the records the builder already holds are
    // examined FIRST (a group's statements need not be adjacent, so records
    // an earlier run handed on may still carry this object's data), and the
    // stream is read only once they are spent.  *queued* is how many remain.
    bool _scan_record(char* buf, std::size_t n, std::size_t& queued) {
        if (queued) {
            --queued;
            return _next_record(buf, n);
        }
        // The group's terminator may have been on a record this builder has
        // ALREADY read — the one-line form ``&g a=1,2,3, /`` states data and
        // terminator on the same record, and its tail is queued without the
        // `/` (see the constructor).  Once that has happened the group's
        // text is entirely behind us, so a stream read here would consume the
        // NEXT group's records and leave nothing for the next READ: measured,
        // three one-line groups read in a row gave IOSTAT 0, -1, -1 while
        // gfortran gives 0, 0, 0 (gap_dg_pr17285).
        if (_group_ended) return false;
        if (fgets(buf, (int)n, fp) == nullptr) {
            _eof_seen = true;
            return false;
        }
        _note_record(buf);
        return true;
    }

    // Does the text at *p* begin THIS object's designator — the same name,
    // with or without subscripts, followed by ``=``?  One record may state
    // one object more than once (F2018 10.11.3.3), so the reader needs to
    // tell "this object again" from "the next object" after a value run
    // stops at a designator.
    static bool _begin_same_designator(const char* p, const char* name) {
        if (!p) return false;
        const char* q = p;
        while (*q == ' ' || *q == '\t' || *q == ',') ++q;
        if (!_names_here(q, name)) return false;
        q += std::strlen(name);
        while (*q == ' ' || *q == '\t') ++q;
        if (*q == '(') {
            int depth = 0;
            while (*q) {
                if (*q == '(') ++depth;
                else if (*q == ')') { --depth; if (depth == 0) { ++q; break; } }
                ++q;
            }
            while (*q == ' ' || *q == '\t') ++q;
        }
        return *q == '=';
    }

    // Does this record BEGIN a new object designator — `name=`, `name =`,
    // `name(i,j) =`?  A namelist value list ends where the next object's
    // assignment begins, whether or not the list's own record ended with a
    // value separator, so this is what decides the end of a continuation.
    // A VALUE never looks like one: a number starts with a digit or a sign,
    // a quoted string with a quote, and a bare `T`/`F` is not followed by
    // `=`.  A leading `&`/`$` (a new group header) is not an object of this
    // group either and ends the list too.
    // Does *p* begin THIS object's designator — the name *name*, delimited on
    // the right as `_find_assign` requires?  Only the NAME is compared here;
    // the subscripts and the `=` are `_find_assign`'s to read, so the two
    // scans cannot disagree about where a designator starts.
    static bool _names_here(const char* p, const char* name) {
        while (*p == ' ' || *p == '\t') ++p;
        for (; *name; ++p, ++name)
            if (toupper((unsigned char)*p) != toupper((unsigned char)*name))
                return false;
        return !(_is_alpha(*p) || _is_digit(*p));
    }

    static bool _begins_designator(const char* buf) {
        const char* p = buf;
        while (*p == ' ' || *p == '\t') p++;
        if (*p == '&' || *p == '$') return true;
        if (!((*p >= 'A' && *p <= 'Z') || (*p >= 'a' && *p <= 'z')
              || *p == '_'))
            return false;
        while ((*p >= 'A' && *p <= 'Z') || (*p >= 'a' && *p <= 'z')
               || (*p >= '0' && *p <= '9') || *p == '_')
            ++p;
        // A COMPONENT designator continues past `%`: F2018 R915 makes a
        // data-ref a sequence of part-refs, and the object a namelist add is
        // KEYED by is the whole `%` path (`beam_init%grid(1)%n_x`).  Reading
        // only one part made such a record unrecognizable as ANY object's
        // designator, so an add that had filled its own object consumed it
        // and the add keyed by that path never saw it (measured:
        // gap_dg_namelist_77's ``n_x`` stayed unset).
        for (;;) {
            while (*p == ' ' || *p == '\t') ++p;
            if (*p == '(') {                   // subscripts before the `=`
                int depth = 0;
                while (*p && (*p != '\n')) {
                    if (*p == '(') ++depth;
                    else if (*p == ')') { --depth; if (depth == 0) { ++p; break; } }
                    ++p;
                }
                continue;
            }
            if (*p != '%') break;
            ++p;
            while (*p == ' ' || *p == '\t') ++p;
            if (!((*p >= 'A' && *p <= 'Z') || (*p >= 'a' && *p <= 'z')
                  || *p == '_'))
                return false;
            while ((*p >= 'A' && *p <= 'Z') || (*p >= 'a' && *p <= 'z')
                   || (*p >= '0' && *p <= '9') || *p == '_')
                ++p;
        }
        while (*p == ' ' || *p == '\t') ++p;
        return *p == '=';
    }

    // Does the value list on this record CONTINUE on the next one?  Only a
    // trailing value separator continues it: a record ending at a value (or
    // at `/`) ends the list even if more elements of the object remain
    // unread — the rest of the object keeps its previous contents, which is
    // what Fortran's partial assignment means.
    //
    // "Trailing separator" is decided after the record's TERMINATOR and any
    // other non-printing bytes, not after `\r\n` alone: the terminator
    // belongs to the record, not to the list, and what a producer puts in it
    // is not this reader's business.  Reading for `\r`/`\n`/blank by name
    // made the decision depend on which of those a producer chose — a record
    // written with a `char(23)` terminator (the CRLF of a CHARACTER
    // concatenation that lost its width, see gfortran.dg/namelist_90) then
    // looked like a list that had ENDED, and every value after the first
    // record was dropped.  A byte below the printable range cannot be part
    // of a value, so skipping it is the same rule for every terminator.
    static bool _record_continues(const char* buf) {
        const char* end = buf + std::strlen(buf);
        while (end > buf && (unsigned char)end[-1] < 0x21)
            --end;
        return end > buf && end[-1] == ',';
    }

    // Integer read
    //
    // The value must BE an integer: an INTEGER object takes an integer
    // literal (sign, digits, optional kind suffix — F2018 10.11.6 makes
    // blanks in an input field insignificant), and anything else is the
    // conversion error 12.11.5 reports through IOSTAT.  ``atoll`` instead
    // stops at the first character it cannot use and returns what it has —
    // it read the deck's ``42.36`` into an INTEGER component as 42 and
    // reported success (measured: gap_dg_namelist_96's second group).
    template<typename T,
        typename std::enable_if<std::is_integral<T>::value, int>::type = 0>
    namelist_read_builder& add(const char* varname, T& value) {
        if (error_code) return *this;
        _subs subs;
        char v[4096];
        if (_scan_group(varname, subs, v, sizeof(v))) {
            long long iv = 0;
            if (!_nml_int_value(_token(v).c_str(), iv)) {
                error_code = 4;
                return *this;
            }
            value = (T)iv;
        } else if (!_group_found) {
            error_code = 1;   // no such group in the stream
        }
        return *this;
    }

    // Logical (f2c_l4 / f2c_l8).  Input is `T`/`F`/`.TRUE.`/`.FALSE.` in any
    // case (F2018 10.11.3.3: a logical value is written as `T`/`F`, optionally
    // preceded by a period and with the period's partner), so the value is
    // read from the token's first LETTER — `.FALSE.` and `F` are one value.
    // A token that states neither letter leaves the object untouched and sets
    // the error, rather than storing a plausible-looking false.
    template<typename T,
        typename std::enable_if<is_f2c_logical<T>::value, int>::type = 0>
    namelist_read_builder& add(const char* varname, T& value) {
        if (error_code) return *this;
        _subs subs;
        char v[4096];
        if (_scan_group(varname, subs, v, sizeof(v))) {
            bool ok = false;
            const bool tv = _nml_logical_token(_token(v).c_str(), ok);
            if (!ok) { error_code = 4; return *this; }
            value = tv;
        } else if (!_group_found) {
            error_code = 1;   // no such group in the stream
        }
        return *this;
    }

    // Float/double read
    template<typename T,
        typename std::enable_if<std::is_floating_point<T>::value, int>::type = 0>
    namelist_read_builder& add(const char* varname, T& value) {
        if (error_code) return *this;
        _subs subs;
        char v[4096];
        if (_scan_group(varname, subs, v, sizeof(v)))
            value = (T)std::atof(_clean_real(_token(v).c_str()).c_str());
        else if (!_group_found) error_code = 2;   // no such group in the stream
        return *this;
    }

    // ── SCALAR POINTER / ALLOCATABLE (``f2c::scalar_ptr<T>``) ────────
    //
    // The counterpart of the WRITE overload of the same shape: a group that
    // names a POINTER or ALLOCATABLE object transfers its TARGET (F2018
    // 12.6.4.4), and the object the generated code declares IS the
    // descriptor.  ``value = <read>`` is exactly the intrinsic assignment
    // the descriptor exists to forward — it writes through the pointer when
    // one is associated and allocates otherwise, which is what a namelist
    // read into an unallocated ALLOCATABLE must do (F2018 10.11.3.5 gives
    // the object the value the input states; it does not require the input
    // to have been allocated first).
    template<typename T>
    namelist_read_builder& add(const char* varname, scalar_ptr<T>& value) {
        if (error_code) return *this;
        T tmp{};
        add(varname, tmp);
        if (!error_code) value = tmp;
        return *this;
    }

    template<typename T>
    namelist_read_builder& add(const char* varname, common_ref<T> value) {
        if (error_code) return *this;
        T tmp = value._load();
        add(varname, tmp);
        if (!error_code) value._store(tmp);
        return *this;
    }

    // Complex read (f2c_c8 / f2c_c16) — `(re,im)`, or a bare `re` for a value
    // whose imaginary part is absent (Fortran writes the pair, but a
    // hand-written group may state just the real part).
    namelist_read_builder& add(const char* varname, f2c_c8& value) {
        if (error_code) return *this;
        _subs subs;
        char v[4096];
        if (_scan_group(varname, subs, v, sizeof(v))) {
            f2c_r8 re = 0, im = 0;
            char* _cv = v;   // this overload ends at _value_end_c
            if (!_nml_complex_token(_cv, re, im)) {
                error_code = 4;
                return *this;
            }
            value.r = (f2c_r4)re;
            value.i = (f2c_r4)im;
        } else if (!_group_found) {
            error_code = 1;
        }
        return *this;
    }

    namelist_read_builder& add(const char* varname, f2c_c16& value) {
        if (error_code) return *this;
        _subs subs;
        char v[4096];
        if (_scan_group(varname, subs, v, sizeof(v))) {
            f2c_r8 re = 0, im = 0;
            char* _cv = v;   // this overload ends at _value_end_c
            if (!_nml_complex_token(_cv, re, im)) {
                error_code = 4;
                return *this;
            }
            value.r = re;
            value.i = im;
        } else if (!_group_found) {
            error_code = 1;
        }
        return *this;
    }

    // fstring read (character scalar)
    template<size_t N>
    namelist_read_builder& add(const char* varname, f2c::fstring<N>& value) {
        if (error_code) return *this;
        _subs subs;
        char v[4096];
        if (_scan_group(varname, subs, v, sizeof(v)))
            value = _unquote(_token(v)).c_str();
        else if (!_group_found) error_code = 3;   // no such group in the stream
        return *this;
    }

    // ── ARRAY object ────────────────────────────────────────────
    // `namelist /funits/ ftn` with `character(len=80), dimension(11:21) :: ftn`,
    // `namelist /a/ x` with `integer, dimension(-4:-2) :: x`, `logical ::
    // l(2)`, `real(8) :: senid(30)`, and every rank — the emitter writes each
    // as a single `add("ftn", ftn)` / `add("x", x)` and the shape comes from
    // the container (see `_nml_is_array_v`), so this ONE overload serves them
    // all.  Only how a VALUE is spelled depends on the element.
    //
    // The spellings the corpus's own deck
    // (`benchmarks/NASTRAN-95/bin/nastran.nml`) and gfortran's own tests use:
    //
    //   ftn(11) = 'NONE'        a designator: values start at that element
    //   ftn = 'a','b','c'       an unsubscripted run
    //   l = 4*T,                a repeat count, `k*value`
    //   x(-4:-2) = -4,-3,-2     a section, values in array element order
    //   senid= 1.0 , 2.0 ,      a list CONTINUED on the next record
    //
    // A designator's indices map to a storage slot through the container's
    // OWN lower bounds and extents (`_start_slot` / `_nml_slot_of`), which is
    // what makes `dimension(11:21)` store element 11 in slot 0 — so
    // `ftn(11)` reads back what the deck's `ftn(11) = ...` wrote.  A
    // designator outside the object is a RUNTIME ERROR, reported through
    // IOSTAT (F2018 10.11.3.5), not a line silently skipped.
    //
    // Values are written from that slot FORWARD in array element order and
    // stop when the values or the object run out; elements the list does not
    // reach keep their previous contents, which is what Fortran's partial
    // assignment means.  Reading the whole list, not just the first value,
    // matters for the run spelling: stopping at one element would leave the
    // rest of the record unconsumed, and a later `add` could then match
    // against this one's leftovers.
    template<typename A,
        typename T = _nml_elem_t<A>,
        // Same constraint as the WRITE overload, for the same reason: a
        // derived-type array is the emitter's to expand, and an unexpanded
        // one must fail at the call site rather than inside this header.
        std::enable_if_t<_nml_is_array_v<A>
                         && _nml_kind_of<T>() != _nml_kind::other, int> = 0>
    namelist_read_builder& add(const char* varname, A& value) {
        if (error_code) return *this;
        bool any = false;
        int cursor = -1;                    // -1: this object's assignment not seen
        //: Records this add walked past AFTER its object was full, kept in
        //: stream order for the `add`s that follow (see the filled branch).
        std::deque<std::string> later;
        //: Flat step of the running value list (a strided section).
        int run_step = 1;
        //: The designator the running list belongs to, and how many of its
        //: positions are still unwritten.  A continued list stays inside the
        //: range it started in (``-1`` = the object's own extent).
        _subs subs;
        int remaining = -1;
        char buf[4096];
        // A whole-array element stream this add is a component of hands it
        // its own values before any record is read (see
        // ``_element_stream_fill``).  The main loop is then not entered: the
        // object was stated by that stream, not by a record of its own, and
        // any further records are other objects' (the tail scan below still
        // hunts for LATER statements of this same object).
        bool from_stream = false;
        if (_element_matches(varname)) {
            if (_element_stream_fill(value) > 0) {
                any = true;
                from_stream = true;
            }
        }
        for (;;) {
            if (from_stream) break;
            if (!_next_record(buf, sizeof(buf))) break;
            if (_is_group_end(buf)) {
                // The `/` closes the group: it is NOT part of the value list,
                // and a later `add` must still see it.  Restored to the
                // FRONT: the queue is in stream order, and a record this add
                // read and could not use must stay ahead of whatever is
                // already waiting (see ``_pending``).
                _pending.push_front(std::string(buf));
                break;
            }
            if (_is_comment_line(buf)) continue;   // skipped, not an object
            if (_is_blank_record(buf)) continue;   // no value, not the end
            char* p = nullptr;
            if (cursor < 0) {
                p = _value_of(buf, sizeof(buf), varname, subs);
                if (!p) {
                    // Before giving up on the record: does it state the WHOLE
                    // array this key is a component of — ``x = 3, 4, 'dd', …``
                    // with no subscripts?  Then it is not an object of its
                    // own; its values belong to the elements' components in
                    // order, this add takes the first of them, and the rest
                    // stay on the stream for the `add`s that follow.
                    if (!_element_open && _start_element_stream(buf, varname)) {
                        if (_element_stream_fill(value) > 0) any = true;
                        from_stream = true;
                        break;
                    }
                    // Another object's record: kept for the next `add`, so it
                    // can still find it.  A record no object can claim is
                    // consumed instead — keeping it would have every `add`
                    // read it again and the reader never advance (see
                    // ``_could_be_designator``).
                    if (_could_be_designator(buf)) {
                        _pending.push_front(std::string(buf));
                        break;
                    }
                    continue;
                }
                any = true;
                const int start = _start_slot(value, subs);
                if (start == -2) continue;  // designator form not modelled
                if (start < 0) { error_code = 3; return *this; }
                cursor = start;
                run_step = _slot_step(value, subs);
                remaining = _range_count(value, subs);
            } else {
                // The list is running: it ends at the record that begins the
                // NEXT object's assignment, and that record belongs to the
                // next `add`.
                if (_begins_designator(buf)) {
                    _pending.push_front(std::string(buf));
                    break;
                }
                p = buf;
            }
            {
                const int _before = cursor;
                cursor = _fill_run(value, p, cursor, run_step, remaining,
                                   subs.has_sub ? subs.sub_lo : -1,
                                   subs.has_sub ? subs.sub_hi : -1);
                if (remaining > 0)
                    remaining -= (cursor - _before + run_step - 1) / run_step;
            }
            // ONE RECORD may state THIS object several times
            // (``a(1,:)=1 2 3, a(2,:)=4,5,6, a(3,:)=7 8 9 /``) and the later
            // statements win (F2018 10.11.3.3), so a remaining statement of
            // this object is applied before the loop moves on.  The run
            // itself stops at the next designator — which may be this
            // object's own — and leaving it there ended the object after its
            // first statement (measured: gap_dg_namelist_61's STOP 7).
            for (;;) {
                if (!_begin_same_designator(p, varname)) break;
                _subs more;
                char* q = _find_assign(p, varname, more);
                const int st = q ? _start_slot(value, more) : -2;
                if (q == nullptr || st < 0) break;
                cursor = _fill_run(value, q, st, _slot_step(value, more),
                                   _range_count(value, more),
                                   more.has_sub ? more.sub_lo : -1,
                                   more.has_sub ? more.sub_hi : -1);
                p = q;
                subs = more;
                run_step = _slot_step(value, more);
                remaining = _range_count(value, more);
            }
            // The run stopped where a value it cannot take starts, or the
            // object filled.  Either way, when what follows is the NEXT
            // OBJECT's designator, the rest of the RECORD belongs to that
            // object: one record routinely carries several objects'
            // assignments (``&nml str = "a","b","cde", j = 5 /``), and
            // dropping the tail left the later object unread — it kept its
            // previous value (measured: gap_dg_namelist_56's ``j`` stayed
            // -42).
            //
            // The FILLED case used to break before this test, so an object
            // whose value list ended together with the record's own scope
            // swallowed every object named after it.  Measured: a group
            // ``namelist /n/ ap, f`` with ``integer, pointer :: ap(:)`` and
            // ``type(t) :: f(2)`` written on one record — ``AP=98,99,
            // F(1)%C1=11, F(2)%C1=12`` — left ``f`` untouched, because the
            // array add filled on ``99`` and took the rest of the line with
            // it (gap_dg_namelist_69's nml2 group).
            //
            // The test skips the VALUE SEPARATOR first (``_stash_from``): the
            // run ends just after its last value, so what follows routinely
            // begins with the comma that separated them, and asking
            // ``_begins_designator`` on that position answered "no" for every
            // record that carried a later object at all.
            if (_stash_from(p)) break;
            if (cursor >= (int)value.size()) break;     // object filled
            if (!_record_continues(buf)) break;         // list ended here
        }
        // F2018 10.11.3.3: a group may state an object MORE THAN ONCE, and
        // the later values win.  The statements need not be adjacent — the
        // corpus's own decks and gfortran's tests write `NAMES = 25*'0'`,
        // then other objects, then `NAMES(2,2) = 'frogger'`.  The main loop
        // above stops at the first point this object's data ends (it filled,
        // the list ended, or another object's designator appeared), so the
        // rest of the group is walked here: a record that names THIS object
        // is applied at the slot its own subscripts name, and every other
        // record is handed back IN ORDER for the `add`s that follow.  The
        // pass reads forward only and stops at the group's `/`, so it
        // terminates; re-queueing a record as it is read would hand it back
        // to this same loop forever.
        if (any) {
            // The walk starts at the records this add already walked past
            // (the queue), then at its own read position.  Reading the
            // stream directly skipped them: an object stated after another
            // object's record — `NAMES(2,2)=...` following `NAMES3 = ...` —
            // had already been handed on to the queue, and the tails scan
            // never saw it (measured: gap_dg_namelist_24's `names(2,2)`).
            std::size_t scan_queued = _pending.size();
            for (;;) {
                if (!_scan_record(buf, sizeof(buf), scan_queued)) break;
                if (_is_group_end(buf)) {
                    _pending.push_front(std::string(buf));
                    break;
                }
                _subs again;
                char* q = _find_assign(buf, varname, again);
                const int start = q ? _start_slot(value, again) : -2;
                if (q == nullptr || start < 0) {
                    later.push_back(std::string(buf));
                    continue;
                }
                // One record may state THIS object several times
                // (``a(1,:)=1 2 3, a(2,:)=4,5,6 /``) — the same rule the main
                // loop applies, for the records this pass reaches first.
                int cur = start;
                for (;;) {
                    cur = _fill_run(value, q, cur,
                                    _slot_step(value, again),
                                    _range_count(value, again),
                                    again.has_sub ? again.sub_lo : -1,
                                    again.has_sub ? again.sub_hi : -1);
                    if (!_begin_same_designator(q, varname)) break;
                    _subs more;
                    char* q2 = _find_assign(q, varname, more);
                    const int st2 = q2 ? _start_slot(value, more) : -2;
                    if (q2 == nullptr || st2 < 0) break;
                    q = q2;
                    again = more;
                    cur = st2;
                }
                cursor = cur;
            }
        }
        // An object the data does not mention keeps its value, and so does
        // a TRAILING element the value list never reaches: F2018 10.11.3.4
        // gives a NULL value only to a value POSITION that is empty
        // (``x = 1, , 3``), not to the elements past the end of the list.
        // gfortran confirms it — a 3-value list into a 4-element array
        // leaves the fourth untouched — so no fill happens here.
        // Not mentioned by the data: unchanged, and not an error while the
        // GROUP itself was there (see ``_group_found``).
        while (!later.empty()) {
            _pending.push_front(std::move(later.back()));
            later.pop_back();
        }
        if (!any && !_group_found) error_code = 3;
        return *this;
    }

    // ── ARRAY of a DERIVED TYPE (``nml_derived_rows``) ──────────────
    // The READ counterpart of the WRITE overload of the same shape: each
    // element's each component is assigned through the overload for its own
    // type, under the designator the element's position states.  A group's
    // assignments are unordered (F2018 10.11.3.3), and ``_scan_group``
    // already re-stashes every record another object owns, so visiting the
    // components in declaration order is enough for the data to be stated in
    // any order — including the compact ``x = v1, v2, …`` form, which
    // ``_start_element_stream`` recognises from the designators used here.
    //
    // The bundle is taken by CONST reference: it is a HANDLE — the array it
    // points at is what gets written, and the handle itself is an rvalue at
    // every call site (``.add("x9", f2c::nml_rows(x9, ...))``).  Binding it
    // by non-const reference made every such call unbindable ("cannot bind
    // non-const lvalue reference ... to an rvalue").
    template<typename A, typename... Ms>
    namelist_read_builder& add(const char* varname,
                               const nml_derived_rows<A, Ms...>& rows) {
        if (error_code) return *this;
        rows.each(varname, [this](const std::string& d, auto& v) {
            add(d.c_str(), v);
        });
        return *this;
    }

private:
    // ── The array reader's two steps, as members so both share the class's
    //    token/shape helpers ──

    // Subscripts on one assignment's target: `ftn(11) = ...` records 11.
    // Up to 7, Fortran's rank limit.
    struct _subs {
        int n = 0;
        int idx[7] = {0};
        //: Per dimension, the STEP the designator's range states
        //: (`NAMES2(1:5:2,2)` → step 2 on dimension 1).  A single index has
        //: no range at all and keeps the default 1.
        int step[7] = {1, 1, 1, 1, 1, 1, 1};
        //: Per dimension, whether the designator stated a RANGE.  A range on
        //: a dimension other than the first denotes elements that are not
        //: contiguous in the container's flat order, which this reader does
        //: not model (`_start_slot` returns -2).
        bool ranged[7] = {false, false, false, false, false, false, false};
        //: Per dimension, whether the range's LOWER bound was ELIDED
        //: (``a(1,:)``, ``a(:,2)``, ``a(:5)``).  F2018 9.5.3.3 makes an
        //: omitted bound the ARRAY'S OWN, so the value can only come from the
        //: object — `_start_slot` fills it in from the container.
        bool elided[7] = {false, false, false, false, false, false, false};
        //: Per dimension, the UPPER bound the range states, when it states
        //: one.  A range names a FINITE set of positions (``a(1,:)`` is one
        //: row, not "every third slot until the object ends"), so the run it
        //: starts must stop there — otherwise a longer value list spilled
        //: into the next row, silently.
        int hi[7] = {0, 0, 0, 0, 0, 0, 0};
        bool has_hi[7] = {false, false, false, false, false, false, false};
        //: A SUBSTRING range after the subscripts — ``ch(2)(1:1)`` names the
        //: first character of element 2.  Fortran states the subscripts and
        //: the substring in two paren groups, so a second group is never a
        //: second dimension; it is the character range the value goes into,
        //: and the rest of the element keeps its characters (F2018
        //: 10.2.1.3).  1-based and inclusive.
        bool has_sub = false;
        int sub_lo = 1;
        int sub_hi = 0;
    };

    // Read the group's remaining records looking for ONE object, and hand
    // every other record on to the objects that follow.
    //
    // A namelist's assignments are UNORDERED (F2018 10.11.3.3): the data may
    // state any object in any order, while the builder's ``add`` calls come
    // in declaration order.  A reader that stops at the first record
    // belonging to ANOTHER object therefore reaches that object's line only
    // when the two orders happen to agree — measured: gap_dg_namelist_52
    // writes ``adjoint%solver_type`` before
    // ``adjoint%screen_io_fs_ntime%begin``, the declarations are in the other
    // order, and the second object was never assigned.
    //
    // So a miss KEEPS SCANNING instead of stopping, and the records that are
    // not this object's are restored to ``_pending`` in stream order for the
    // next ``add``.  A HIT stops at once: ``_element_hit`` keeps the record
    // itself while it still holds values of a later component
    // (``tracer(1) = 'DIC', .true.`` supplies both), so reading on after a
    // hit would take that record a second time and hand its NEXT value to
    // the same key (measured: gap_dg_namelist_79's sname became .true.).
    //
    // The drained records are collected LOCALLY before being put back: a
    // record pushed onto the queue it is being read from would be served
    // again immediately and the scan would never advance.
    bool _scan_group(const char* varname, _subs& subs, char* value,
                     std::size_t n) {
        std::deque<std::string> others;
        bool hit = false;
        char buf[4096];
        while (_next_record(buf, sizeof(buf))) {
            if (_is_group_end(buf)) { others.push_back(buf); break; }
            if (_is_comment_line(buf)) continue;
            if (_is_blank_record(buf)) continue;
            char* v = _value_of(buf, sizeof(buf), varname, subs);
            if (v) {
                std::snprintf(value, n, "%s", v);
                hit = true;
                // The rest of THIS record may name further objects: a group
                // may put several assignments on one record, and an INTERNAL
                // file's single record IS the whole group.  Offer what follows
                // this object's own value to the `add`s that come next —
                // `_value_end_c` is the "one value" authority (a quoted
                // CHARACTER run, a `(re,im)` COMPLEX pair, or a bare token).
                // A HIT leaves the record out of `others` (the loop breaks),
                // so without this its tail reached no `add` at all (measured:
                // gap_dg_namelist_internal recovered only `i` of its three
                // objects).
                _stash_from(_value_end_c(v));
                break;
            }
            char* ev = nullptr;
            if (_element_hit(buf, varname, ev)) {
                std::snprintf(value, n, "%s", ev);
                hit = true;
                break;
            }
            if (_derived_record == buf) continue;   // used-up element record
            others.push_back(buf);
        }
        for (auto it = others.rbegin(); it != others.rend(); ++it)
            _pending.push_front(*it);
        return hit;
    }

    // The STARTING slot a designator names, or -1 when the designator lies
    // outside the object, or -2 for a designator form this reader does not
    // model (a section of a rank>1 object — `a(1:5:2,2)` — whose element
    // stride is not the array's own, so writing from its first index would
    // put values in elements the source never named).
    //
    // A whole-element designator is one index per dimension and maps through
    // the container's bounds.  A designator that states a RANGE
    // (`x(-4:-2)`, `x(1:10)`) names the object starting at its FIRST index:
    // the value list then fills forward in array element order, which is
    // what makes `number(1:10) = 10*42` fill ten elements and `x(1:2) = 0`
    // (an out-of-bounds section of `x(-4:-2)`) the error the standard makes
    // it.  No designator means the object's first element.
    // Which dimension the designator states a RANGE on: -1 for none, and -2
    // for MORE THAN ONE — a section ranged in two dimensions is a block, not
    // one arithmetic progression, so the flat running list cannot express it
    // (``_start_slot`` refuses it).
    static int _ranged_dim(const _subs& subs) {
        int d = -1;
        for (int k = 0; k < subs.n; ++k)
            if (subs.ranged[k]) {
                if (d >= 0) return -2;
                d = k;
            }
        return d;
    }

    template<typename A>
    static int _start_slot(const A& value, const _subs& subs) {
        if (subs.n == 0) return 0;
        if (subs.n != _nml_rank_v<A>) return -2;
        if (_ranged_dim(subs) == -2) return -2;
        // An ELIDED lower bound is the dimension's own (F2018 9.5.3.3), so it
        // is resolved here, where the container finally has a say.  A
        // designator with no elided bound keeps the array it was recorded in
        // — no copy on the common path.
        if (subs.elided[0] || subs.elided[1] || subs.elided[2]) {
            int idx[7];
            for (int d = 0; d < subs.n; ++d)
                idx[d] = subs.elided[d] ? _nml_lbound(value, d) : subs.idx[d];
            return _nml_slot_of(value, idx, subs.n);
        }
        return _nml_slot_of(value, subs.idx, subs.n);
    }

    // The FLAT step between the elements a designator's range names,
    // defaulting to 1 (no range, or a range whose step was not stated).
    //
    // The step a range denotes is its OWN step times the flat stride of the
    // dimension it sits on — the product of the extents below it.  Only the
    // first dimension's stride is 1, which is why reading ``subs.step[0]``
    // served the ``x(1:10)`` spelling and nothing else: ``a(1,:)`` on a 3x3
    // walks slots 0, 3, 6 and had no way to say so (measured:
    // gap_dg_namelist_61's ``a(1,:) = 1 2 3``, which stored nothing at all
    // because the designator was refused).
    template<typename A>
    static int _slot_step(const A& value, const _subs& subs) {
        const int d = _ranged_dim(subs);
        if (d < 0) return 1;
        if (d == 0) return subs.step[0];
        int stride = 1;
        for (int k = 0; k < d; ++k) stride *= _nml_extent(value, k);
        return stride * subs.step[d];
    }

    // How many VALUES the designator's range can take: the number of
    // positions from its lower bound to its upper, in the range's own step.
    // -1 when no dimension is ranged (an unsubscripted or element
    // designator, whose extent is the object's own).
    //
    // This is what keeps a ranged statement to its own elements.  The run it
    // starts moves by ``_slot_step`` and would otherwise continue into the
    // next row — or the next plane — once the range's own positions were
    // exhausted, which is a silent wrong answer rather than an error
    // (``a(1,:) = 1 2 3 4`` on a 3x4 object wrote into ``a(1,4)``).
    template<typename A>
    static int _range_count(const A& value, const _subs& subs) {
        const int d = _ranged_dim(subs);
        if (d < 0) return -1;
        const int lo = subs.elided[d] ? _nml_lbound(value, d) : subs.idx[d];
        const int hi = subs.has_hi[d]
                           ? subs.hi[d]
                           : _nml_lbound(value, d) + _nml_extent(value, d) - 1;
        const int st = subs.step[d] > 0 ? subs.step[d] : 1;
        if (hi < lo) return 0;
        return (hi - lo) / st + 1;
    }

    // Write the values on ONE record into *value* from slot *cursor*, and
    // return the slot after the last one written.  A value is a quoted or
    // blank-delimited character string, a `T`/`F` logical, or a numeric
    // token; a `k*value` repeat writes k of them.  A token that is not a
    // value of the element type ENDS the list: the rest of the record is not
    // this object's (a stray word is not a zero the source never wrote).
    //
    // *p* is advanced to where the run stopped, so the caller can tell the
    // record's remaining text from its own already-consumed assignment (the
    // record may carry the NEXT object's ``name = values`` after this one's
    // list — see the caller's ``_pending`` handoff).  *limit* is the number
    // of VALUES the designator can take (``_range_count``), or -1 for the
    // object's own extent.
    // Assign *s* into the SUBSTRING [lo, hi] of one CHARACTER element,
    // leaving the characters outside the range alone: F2018 10.2.1.3 replaces
    // exactly that many positions, truncating a longer value and blank-filling
    // a shorter one.  ``ch(2)(1:1) = 'q'`` is ``"qi"`` for a ``"ii"`` element,
    // not ``"q"``.
    template<typename E>
    static void _assign_substring(E& el, const std::string& s, int lo, int hi) {
        const int n = (int)el.size();
        if (lo < 1) lo = 1;
        if (hi > n) hi = n;
        if (hi < lo) return;
        std::string buf(el.data(), (std::size_t)n);
        for (int k = lo; k <= hi; ++k) {
            const std::size_t vi = (std::size_t)(k - lo);
            buf[(std::size_t)(k - 1)] = vi < s.size() ? s[vi] : ' ';
        }
        el = buf.c_str();
    }

    template<typename A>
    static int _fill_run(A& value, char*& p, int cursor, int step = 1,
                         int limit = -1, int sub_lo = -1, int sub_hi = -1) {
        using T = _nml_elem_t<A>;
        const int n = (int)value.size();
        if (step < 1) step = 1;
        // The LAST slot this run may write: a ranged designator names a
        // FINITE set of positions, so the run stops inside it even when the
        // object (and the value list) continue past it.
        const int stop_at = limit >= 0 ? cursor + limit * step : n;
        while (cursor < n && cursor < stop_at) {
            while (*p == ' ' || *p == '\t' || *p == ',') ++p;
            if (*p == '\0' || *p == '\n' || *p == '\r' || *p == '!'
                || *p == '/')
                break;
            if (_begins_designator(p)) break;       // the next object's values
            // A repeat count, `k*value`, expands to k elements.
            int repeat = 1;
            char* q = p;
            if (_is_digit(*q)) {
                int m = 0;
                while (_is_digit(*q)) m = m * 10 + (*q++ - '0');
                if (*q == '*') { repeat = m; p = q + 1; }
            }
            if constexpr (_nml_kind_of<T>() == _nml_kind::character) {
                // Quoted text keeps its blanks; an unquoted run is
                // blank-delimited, which is how a `delim='none'` write of a
                // CHARACTER array reads back (the blank padding IS the
                // separator there).
                std::string s;
                if (*p == '\'' || *p == '"') {
                    const char quote = *p++;
                    char* end = strchr(p, quote);
                    if (!end) break;
                    s.assign(p, end - p);
                    p = end + 1;
                } else {
                    char* start = p;
                    while (*p && *p != ',' && *p != ' ' && *p != '\t'
                           && *p != '\n' && *p != '\r' && *p != '!'
                           && *p != '/')
                        ++p;
                    s.assign(start, p - start);
                }
                for (int r = 0; r < repeat && cursor < n && cursor < stop_at;
                     ++r, cursor += step) {
                    if (sub_lo >= 1)
                        _assign_substring(value.flat_elem(cursor), s, sub_lo,
                                          sub_hi);
                    else
                        value.flat_elem(cursor) = s.c_str();
                }
            } else if constexpr (_nml_kind_of<T>() == _nml_kind::complex) {
                // `(re,im)` — or a bare real for a pair the deck omitted —
                // through the same token parser the scalar overloads use, so
                // a scalar and an array element accept one set of spellings.
                f2c_r8 re = 0, im = 0;
                if (!_nml_complex_token(p, re, im)) break;
                for (int r = 0; r < repeat && cursor < n && cursor < stop_at;
                     ++r, cursor += step) {
                    using CT = std::decay_t<decltype(std::declval<T&>().r)>;
                    T e{static_cast<CT>(re), static_cast<CT>(im)};
                    value.flat_elem(cursor) = e;
                }
            } else {
                const std::string tok = _value_token(p);
                T v{};
                if (!_nml_value_of(tok, v)) break;
                for (int r = 0; r < repeat && cursor < n && cursor < stop_at;
                     ++r, cursor += step)
                    value.flat_elem(cursor) = v;
            }
        }
        return cursor;
    }

    // One numeric/logical token: up to the next value separator — a comma or
    // a BLANK, both of which separate namelist values (F2018 10.11.3.3; the
    // standard's own example is `l = F T`) — the end of the record, or the
    // `/` that closes the group.  *p is advanced past it.
    static std::string _value_token(char*& p) {
        while (*p == ' ' || *p == '\t') ++p;
        char* start = p;
        while (*p && *p != ',' && *p != ' ' && *p != '\t' && *p != '\n'
               && *p != '\r' && *p != '/' && *p != '!')
            ++p;
        return std::string(start, p - start);
    }

    // A COMPLEX value `(re,im)` — or a bare `re` — parsed from the record at
    // *p*.  A Fortran complex literal is a parenthesised pair; the real and
    // imaginary parts are ordinary REAL tokens, so they are read through the
    // same D-exponent normalisation a REAL read uses.
    //
    // *p* is advanced past the value, like every other token scanner here:
    // the ARRAY reader walks a value list through this call, and a scanner
    // that consumed nothing re-read the first element for every slot
    // (measured: gap_dg_namelist_16's `z(2)` became a copy of `z(1)`).  The
    // scalar overloads pass a copy — they take the value's end from
    // `_value_end_c` instead.
    static bool _nml_complex_token(char*& p, f2c_r8& re, f2c_r8& im) {
        while (*p == ' ' || *p == '\t') ++p;
        bool paren = (*p == '(');
        if (paren) ++p;
        const std::string rt = _value_token(p);
        if (rt.empty()) return false;
        const std::string rc = _clean_real(rt.c_str());
        char* end = nullptr;
        re = std::strtod(rc.c_str(), &end);
        if (end == rc.c_str()) return false;
        im = 0;
        while (*p == ' ' || *p == '\t') ++p;
        if (paren && *p == ',') {
            ++p;
            const std::string it = _value_token(p);
            const std::string ic = _clean_real(it.c_str());
            im = std::strtod(ic.c_str(), &end);
            if (end == ic.c_str()) return false;
            while (*p == ' ' || *p == '\t') ++p;
            if (*p == ')') ++p;
        }
        return true;
    }

    // A Fortran logical value (`T`/`F`/`.TRUE.`/`.FALSE.`, any case) → bool.
    // *ok* is false for a token stating neither letter, so a caller can
    // report the error instead of storing a plausible-looking false.
    static bool _nml_logical_token(const char* s, bool& ok) {
        while (*s == ' ' || *s == '\t') ++s;
        if (*s == '.') ++s;
        const char c = (char)toupper((unsigned char)*s);
        if (c == 'T') { ok = true; return true; }
        if (c == 'F') { ok = true; return false; }
        ok = false;
        return false;
    }

    // One value, converted to the element type.  False when the token is not
    // a value of that type at all — the element dispatches on the same
    // `_nml_kind_of` question the WRITE side asks, so the two spellings of a
    // value cannot drift.
    template<typename T>
    static bool _nml_value_of(const std::string& tok, T& out) {
        if (tok.empty()) return false;
        if constexpr (_nml_kind_of<T>() == _nml_kind::logical) {
            bool ok = false;
            const bool v = _nml_logical_token(tok.c_str(), ok);
            if (!ok) return false;
            out = v;
            return true;
        } else if constexpr (std::is_integral_v<T>) {
            const char* s = tok.c_str();
            char* end = nullptr;
            const long long v = std::strtoll(s, &end, 10);
            if (end == s) return false;
            out = static_cast<T>(v);
            return true;
        } else if constexpr (std::is_floating_point_v<T>) {
            const std::string clean = _clean_real(tok.c_str());
            const char* s = clean.c_str();
            char* end = nullptr;
            const double v = std::strtod(s, &end);
            if (end == s) return false;
            out = static_cast<T>(v);
            return true;
        } else {
            return false;
        }
    }

    static bool _is_alpha(char c) {
        return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c == '_';
    }
    static bool _is_digit(char c) { return c >= '0' && c <= '9'; }

    // Find the assignment to *name* on this line and record its subscripts.
    //
    // The match is on the NAME, not on the literal `NAME=`: the corpus's own
    // deck writes `dbmem = 12000000` and `ftn(11) = 'NONE'`, with blanks
    // around the `=`, and a literal `DBMEM=` finds neither.  Matching the
    // name alone also fixes a mis-match the literal had: a name that is the
    // prefix of a longer one (`FTN` vs `FTN11`) would grab the longer one's
    // assignment, so the name is delimited on the right.
    //
    // Returns the value start (past `=` and following blanks), or nullptr.
    // *subs* records any `(i)`, `(i,j)` subscripts that followed the name.
    // F2018 10.11.2: the end of a record has the same effect as a blank
    // character, so one name-value subsequence may be split across records —
    // a designator on one record and its ``=`` and value on a later one is a
    // SINGLE assignment (measured: gap_dg_namelist_43's ``infinity`` followed
    // by blank records and then ``=1/``).  The scanners below work on one
    // record at a time, so a record that states only THIS object's designator
    // is joined with the records that follow before it is scanned.  Only the
    // object being asked for can trigger the join, so no other object's
    // records are consumed.
    char* _value_of(char* buf, std::size_t n, const char* varname,
                    _subs& subs) {
        char* v = _find_assign(buf, varname, subs);
        if (v) return v;
        if (!_names_only(buf, varname)) return nullptr;
        std::size_t len = std::strlen(buf);
        // The records are joined with a BLANK in each other's place: F2018
        // 10.11.2 makes the end of a record a blank character, so the
        // scanner below (which skips blanks) can then read the designator and
        // its ``=`` as one assignment.  Keeping the newlines made the scanner
        // see a line break where the standard says a blank is.
        for (std::size_t i = 0; i < len; ++i)
            if (buf[i] == '\n' || buf[i] == '\r') buf[i] = ' ';
        char more[4096];
        while (len + 1 < n && _next_record(more, sizeof(more))) {
            if (_is_group_end(more)) {
                _pending.push_front(std::string(more));
                break;
            }
            if (_is_comment_line(more)) continue;
            buf[len++] = ' ';
            for (std::size_t m = 0; more[m] && len + 1 < n; ++m)
                buf[len++] = (more[m] == '\n' || more[m] == '\r')
                                 ? ' ' : more[m];
            buf[len] = '\0';
            v = _find_assign(buf, varname, subs);
            if (v) return v;
        }
        return nullptr;
    }

    // Whether *buf* states THIS object's designator and nothing else — the
    // shape that means "the ``=`` and the values are on the following
    // records".  Subscripts are skipped as a balanced parenthesized group;
    // anything else after the name means the record carries a value list,
    // not a split assignment.
    static bool _names_only(const char* buf, const char* name) {
        const char* p = buf;
        while (*p == ' ' || *p == '\t') ++p;
        std::size_t i = 0;
        while (name[i] && toupper((unsigned char)p[i])
                          == toupper((unsigned char)name[i])) ++i;
        if (name[i] != '\0') return false;
        p += i;
        if (_is_alpha(*p) || _is_digit(*p)) return false;
        while (*p == ' ' || *p == '\t') ++p;
        if (*p == '(') {
            int depth = 0;
            do {
                if (*p == '(') ++depth;
                else if (*p == ')') --depth;
                ++p;
            } while (*p && depth > 0);
        }
        while (*p == ' ' || *p == '\t' || *p == '\n' || *p == '\r') ++p;
        return *p == '\0';
    }

    static char* _find_assign(char* buf, const char* name, _subs& subs) {
        subs.n = 0;
        subs.has_sub = false;
        for (char* p = buf; *p; ++p) {
            if (p > buf && (_is_alpha(p[-1]) || _is_digit(p[-1]))) continue;
            size_t i = 0;
            while (name[i] && toupper((unsigned char)p[i])
                              == toupper((unsigned char)name[i])) ++i;
            if (name[i] != '\0') continue;             // did not match
            char* q = p + i;
            // The name must end here: not `ftn11` when the name is `ftn`.
            if (_is_alpha(*q) || _is_digit(*q)) continue;
            while (*q == ' ' || *q == '\t') ++q;
            if (*q == '(') {                           // subscripts
                ++q;
                while (*q && *q != ')' && subs.n < 7) {
                    while (*q == ' ' || *q == '\t') ++q;
                    // A subscript is a signed integer: `x(-4:-2)` and
                    // `x(-5)` are ordinary Fortran designators of an array
                    // whose lower bound is negative, and reading the `-` as
                    // "not a subscript" made such a designator look
                    // UNSUBSCRIPTED — so the object was filled from its first
                    // element instead of written where the source said, or
                    // reported as out of range (gfortran.dg/namelist_20).
                    // The sign belongs here, at the one place subscripts are
                    // read, so every consumer sees the same index.
                    if (_is_digit(*q) || ((*q == '-' || *q == '+')
                                          && _is_digit(q[1]))) {
                        const bool neg = (*q == '-');
                        if (*q == '-' || *q == '+') ++q;
                        int v = 0;
                        while (_is_digit(*q)) v = v * 10 + (*q++ - '0');
                        subs.idx[subs.n++] = neg ? -v : v;
                        while (*q == ' ' || *q == '\t') ++q;
                        if (*q == ':') {
                            // `lo:hi` / `lo:hi:st` — the range's STEP is part
                            // of the designator (F2018 R921), and `1:5:2`
                            // names every SECOND element.  Reading only the
                            // first index put the values on consecutive
                            // elements instead (measured: gap_dg_namelist_24's
                            // ``NAMES2(1:5:2,2)`` filled 1,2,3 where gfortran
                            // fills 1,3,5).
                            const int d = subs.n - 1;
                            subs.ranged[d] = true;
                            ++q;
                            while (*q == ' ' || *q == '\t') ++q;
                            if (_is_digit(*q) || ((*q == '-' || *q == '+')
                                                  && _is_digit(q[1]))) {
                                const bool hneg = (*q == '-');
                                if (*q == '-' || *q == '+') ++q;
                                int hv = 0;
                                while (_is_digit(*q)) hv = hv * 10 + (*q++ - '0');
                                subs.hi[d] = hneg ? -hv : hv;
                                subs.has_hi[d] = true;
                            }
                            while (*q == ' ' || *q == '\t') ++q;
                            if (*q == ':') {
                                ++q;
                                while (*q == ' ' || *q == '\t') ++q;
                                if (_is_digit(*q)) {
                                    int st = 0;
                                    while (_is_digit(*q)) st = st * 10 + (*q++ - '0');
                                    if (st > 0) subs.step[d] = st;
                                }
                            }
                        }
                    } else if (*q == ':') {
                        // A triplet whose LOWER bound is ELIDED — ``:``,
                        // ``:5``, ``:5:2`` (F2018 9.5.3.3).  The bound is the
                        // ARRAY'S own, so it is recorded as elided and
                        // resolved by `_start_slot` against the container.
                        // Not recording the subscript at all made
                        // ``a(1,:)`` look like the rank-1 designator
                        // ``a(1)``, which the rank check then REFUSED — the
                        // object's values were never stored (measured:
                        // gap_dg_namelist_61's ``a(1,:) = 1 2 3``).
                        const int d = subs.n++;
                        subs.ranged[d] = true;
                        subs.elided[d] = true;
                        ++q;
                        while (*q == ' ' || *q == '\t') ++q;
                        if (_is_digit(*q) || ((*q == '-' || *q == '+')
                                              && _is_digit(q[1]))) {
                            const bool hneg = (*q == '-');
                            if (*q == '-' || *q == '+') ++q;
                            int hv = 0;
                            while (_is_digit(*q)) hv = hv * 10 + (*q++ - '0');
                            subs.hi[d] = hneg ? -hv : hv;
                            subs.has_hi[d] = true;
                        }
                        while (*q == ' ' || *q == '\t') ++q;
                        if (*q == ':') {
                            ++q;
                            while (*q == ' ' || *q == '\t') ++q;
                            if (_is_digit(*q)) {
                                int st = 0;
                                while (_is_digit(*q)) st = st * 10 + (*q++ - '0');
                                if (st > 0) subs.step[d] = st;
                            }
                        }
                    } else {
                        while (*q && *q != ',' && *q != ')') ++q;
                    }
                    while (*q == ' ' || *q == '\t') ++q;
                    if (*q == ',') ++q;
                }
                while (*q && *q != ')') ++q;
                if (*q == ')') ++q;
                while (*q == ' ' || *q == '\t') ++q;
            }
            // A SECOND paren group right after the subscripts is the
            // SUBSTRING the value is assigned into — Fortran writes every
            // subscript of a designator in ONE group, so two consecutive
            // groups are ``name(i)(lo:hi)`` and never a second dimension.
            if (*q == '(') {
                ++q;
                int lo = 0, hi = 0;
                bool has_lo = false, has_hi = false, has_colon = false;
                while (*q == ' ' || *q == '\t') ++q;
                if (_is_digit(*q)) {
                    has_lo = true;
                    while (_is_digit(*q)) lo = lo * 10 + (*q++ - '0');
                    while (*q == ' ' || *q == '\t') ++q;
                }
                if (*q == ':') {
                    has_colon = true;
                    ++q;
                    while (*q == ' ' || *q == '\t') ++q;
                    if (_is_digit(*q)) {
                        has_hi = true;
                        while (_is_digit(*q)) hi = hi * 10 + (*q++ - '0');
                    }
                } else if (has_lo) {
                    hi = lo;          // a single position, ``ch(1)(2)``
                    has_hi = true;
                }
                while (*q == ' ' || *q == '\t') ++q;
                if (*q != ')' || !has_lo || (has_colon && !has_hi)) {
                    // Not a range this reader models (an elided bound needs
                    // the object's own length, which `_subs` cannot know).
                    subs.has_sub = false;
                } else {
                    subs.has_sub = true;
                    subs.sub_lo = lo;
                    subs.sub_hi = hi;
                }
                if (*q == ')') ++q;
                while (*q == ' ' || *q == '\t') ++q;
            }
            if (*q != '=') continue;                   // not an assignment
            ++q;
            while (*q == ' ' || *q == '\t') ++q;
            return q;
        }
        return nullptr;
    }

    // Is this record the assignment of the WHOLE derived-type element that
    // *varname* names a component of — ``tracer(1) = 'DIC ', .true.`` for the
    // key ``tracer(1)%sname``?  The key's first part is the element's own
    // designator; a record that assigns THAT element states its components'
    // values in order (F2018 12.6.4.8), one per component, and the caller
    // takes the one at its own position.
    //
    // This is what makes a group whose data uses the ELEMENT form work when
    // the builder is keyed by components: gfortran writes an array of a
    // derived type element-by-element (`TRACER(1)%SNAME=…`,
    // `TRACER(1)%LINI=T,`) and also ACCEPTS the compact element form, so a
    // reader that only matched the component keys would never see the
    // values.
    // The value THIS add takes from a record that assigns the whole derived
    // element its key names a component of.  On a match the record is kept
    // for the next component's ``add`` (the element's values are given in
    // component order), and the returned pointer is the one value belonging
    // to this call.
    bool _element_hit(char* buf, const char* varname, char*& vpos) {
        const std::string el = _element_of(varname);
        if (el.empty()) return false;
        _subs subs;
        if (!_find_assign(buf, el.c_str(), subs)) {
            // The compact SECTION form — ``tracer(:) = 'aa', .true.`` — names
            // every element of the array at once (F2018 12.6.4.8 lets the
            // data state a whole derived-type ARRAY this way), so the values
            // are given in array element order, component by component.  The
            // element keys are visited in exactly that order (the emitter
            // expands the group's members in declaration order), so ONE
            // running position across the record is the right answer — the
            // same one an element-by-element writing of the same data would
            // take.  Only an ALL-ELIDED range qualifies: an explicit bound
            // (`tracer(2:3)`) starts the list somewhere else, which this
            // position counter does not model, and treating it as ``:``
            // would silently put the values on the wrong elements.
            const std::string base = _element_base(el);
            _subs sec;
            if (base.empty() || !_find_assign(buf, base.c_str(), sec))
                return false;
            if (!_elided_range_after(buf, base.c_str())) return false;
        }
        if (_derived_record != buf) {
            _derived_record = buf;
            _derived_pos = 0;
        }
        if (!_element_value(buf, _derived_pos, vpos)) return false;
        ++_derived_pos;
        // Keep the record only while it still carries values of THIS element:
        // once they are used up it is finished, and re-stashing it would stop
        // the stream (every later add would read, re-stash and return without
        // ever advancing).
        char* _more = nullptr;
        if (_element_value(buf, _derived_pos, _more))
            _pending.push_front(std::string(buf));
        return true;
    }

    static std::string _element_of(const char* varname) {
        const char* p = std::strchr(varname, '%');
        return p ? std::string(varname, (size_t)(p - varname))
                 : std::string();
    }

    // Is *varname* a component of the object whose whole-array element stream
    // is open?  ``x(1)%i`` and ``x(2)%m(1)%ch`` are both components of ``x``.
    bool _element_matches(const char* varname) const {
        if (!_element_open) return false;
        const std::string el = _element_of(varname);
        if (el.empty()) return false;
        return _element_base(el) == _element_base_name;
    }

    // The value offset of a record that states `name =` with NO subscript and
    // no component part — the spelling that names a whole ARRAY (F2018
    // 12.6.4.8), as opposed to a designator of one of its elements.
    // ``std::string::npos`` when the record is not that assignment.
    static std::size_t _bare_assign_offset(const char* buf,
                                           const std::string& name) {
        if (name.empty()) return std::string::npos;
        for (const char* p = buf; *p; ++p) {
            if (p > buf && (_is_alpha(p[-1]) || _is_digit(p[-1]))) continue;
            std::size_t i = 0;
            while (name[i] && toupper((unsigned char)p[i])
                              == toupper((unsigned char)name[i])) ++i;
            if (name[i] != '\0') continue;
            const char* q = p + i;
            // `x(1)%i` is a component's designator, not the whole array's.
            if (_is_alpha(*q) || _is_digit(*q) || *q == '(' || *q == '%')
                continue;
            while (*q == ' ' || *q == '\t') ++q;
            if (*q != '=') continue;
            ++q;
            while (*q == ' ' || *q == '\t') ++q;
            return (std::size_t)(q - buf);
        }
        return std::string::npos;
    }

    // Open the whole-array element stream if *buf* states one for this add's
    // object.  The values of such a record belong to the ELEMENTS' components
    // in array element order, so the record is not an object of its own: it is
    // consumed one component at a time by the ``add`` calls that follow.
    bool _start_element_stream(const char* buf, const char* varname) {
        const std::string el = _element_of(varname);
        if (el.empty()) return false;
        const std::string base = _element_base(el);
        const std::size_t off = _bare_assign_offset(buf, base);
        if (off == std::string::npos) return false;
        _element_base_name = base;
        _element_record = buf;
        _element_off = off;
        _element_open = true;
        return true;
    }

    // Fill *value* from the open element stream, pulling the records the
    // value list continues on.  Returns how many elements were filled; the
    // stream is closed when the list ends (the record does not continue, or
    // what follows begins a new object's assignment) or the group ends.
    template<typename A>
    int _element_stream_fill(A& value) {
        const int n = (int)value.size();
        int cursor = 0;
        while (cursor < n) {
            char* p = &_element_record[_element_off];
            cursor = _fill_run(value, p, cursor);
            _element_off = (std::size_t)(p - &_element_record[0]);
            if (cursor >= n) break;
            if (!_record_continues(_element_record.c_str())) {
                _element_open = false;
                break;
            }
            char buf[4096];
            if (!_next_record(buf, sizeof(buf)) || _is_group_end(buf)
                || _is_comment_line(buf) || _is_blank_record(buf)
                || _begins_designator(buf)) {
                if (buf[0] && (_is_group_end(buf) || _begins_designator(buf)))
                    _pending.push_front(std::string(buf));
                _element_open = false;
                break;
            }
            _element_record = buf;
            _element_off = 0;
        }
        return cursor;
    }

    // The OBJECT NAME of an element key: ``tracer(1)`` -> ``tracer``.
    static std::string _element_base(const std::string& el) {
        const std::size_t p = el.find('(');
        return p == std::string::npos ? std::string() : el.substr(0, p);
    }

    // Does *name* in this record carry an ALL-ELIDED subscript group —
    // ``name(:)`` or ``name(:,:)``?  Exactly the spelling whose value list
    // runs over every element in array element order.
    static bool _elided_range_after(const char* rec, const char* name) {
        const std::string n = name;
        for (const char* p = rec; *p; ++p) {
            if (std::strncmp(p, n.c_str(), n.size()) != 0) continue;
            if (p > rec && (_is_alpha(p[-1]) || _is_digit(p[-1]))) continue;
            const char* q = p + n.size();
            while (*q == ' ' || *q == '\t') ++q;
            if (*q != '(') continue;
            for (++q; *q && *q != ')' && *q != '\n'; ++q)
                if (*q != ':' && *q != ',' && *q != ' ' && *q != '\t')
                    return false;
            return *q == ')';
        }
        return false;
    }

    // The *pos*-th value on a derived element's record: a pointer to its
    // first character, or false when the record carries fewer values than
    // that (the element's remaining components keep their previous contents
    // — the standard's partial assignment).  The caller parses the value with
    // its own type's reader, exactly as it does for a component-keyed value.
    static bool _element_value(char* rec, int pos, char*& out) {
        char* p = std::strchr(rec, '=');
        if (!p) return false;
        ++p;
        for (int k = 0;; ++k) {
            while (*p == ' ' || *p == '\t' || *p == ',') ++p;
            if (!*p || *p == '/' || *p == '!' || *p == '\n'
                || *p == '\r')
                return false;
            char* e = _value_end(p);
            if (k == pos) {
                // Terminate the value in place so the ordinary readers
                // (``_token``) see exactly one value, then restore.
                const char saved = *e;
                *e = '\0';
                out = p;
                *e = saved;
                return true;
            }
            p = e;
            if (*p == ',') ++p;
        }
    }

    // The one value at the start of *p*: a quoted string (quotes stripped) or
    // a blank-terminated token.  The token ends at a comma, the end of the
    // record, or a `/` that closes the namelist group.
    // After an object's values have been taken from a record, the REST of
    // that record may still name further objects: a group may write several
    // assignments on one record (``&n i=1, j=2 /``), and an INTERNAL file's
    // single record IS the whole group.  Keeping the remainder is what lets
    // the next ``add`` find its object; dropping it lost every assignment
    // after the first on the record (measured: gap_dg_namelist_internal,
    // whose whole 250-character internal file is one record and whose read
    // recovered only ``i``).
    // Returns whether a designator was found and stashed, which the callers
    // that must STOP at one use as their own answer (see the array reader's
    // run loop).
    bool _stash_from(char* p) {
        while (*p == ' ' || *p == '\t' || *p == ',' || *p == '\r') ++p;
        if (!*p || !_begins_designator_ptr(p)) return false;
        char* e = p + std::strlen(p);
        while (e > p && (unsigned char)e[-1] < 0x21) --e;
        _pending.push_front(std::string(p, e - p));
        return true;
    }

    // Is a designator beginning at *p*?  ``_begins_designator`` takes the
    // record, whose leading blanks it skips; this is the same predicate for
    // a position INSIDE a record, so the one rule serves both.
    static bool _begins_designator_ptr(const char* p) {
        char tmp[4096];
        std::snprintf(tmp, sizeof(tmp), "%s", p);
        return _begins_designator(tmp);
    }

    // The position just past the ONE value that starts at *p* — a quoted
    // character string (whose doubled quote is an escaped quote, not the
    // end) or a bare token.  Used to find where an object's own values end,
    // so what follows them can be offered to the next ``add``.
    static char* _value_end(char* p) {
        while (*p == ' ' || *p == '\t') ++p;
        if (*p == '\'' || *p == '"') {
            const char q = *p++;
            while (*p) {
                if (*p == q) {
                    if (p[1] == q) { p += 2; continue; }   // doubled quote
                    ++p;
                    break;
                }
                ++p;
            }
            return p;
        }
        while (*p && *p != ',' && *p != ' ' && *p != '\t' && *p != '\n'
               && *p != '\r' && *p != '/' && *p != '!')
            ++p;
        return p;
    }

    // The position past a COMPLEX value at *p*: its parenthesised pair is one
    // value, not two, so the `(re,im)` is skipped as a unit before the rest of
    // the record is offered to the next object.
    static char* _value_end_c(char* p) {
        while (*p == ' ' || *p == '\t') ++p;
        if (*p != '(') return _value_end(p);
        int depth = 0;
        while (*p) {
            if (*p == '(') ++depth;
            else if (*p == ')' && --depth == 0) { ++p; break; }
            ++p;
        }
        return p;
    }

    // ONE INTEGER value from *s*: an optional sign, digits, an optional kind
    // suffix (``1_8``), blanks between any of them (F2018 10.11.6 makes
    // blanks in an input field insignificant).  False when the text states
    // anything else — it is the caller's whole value that must be an
    // integer, not the prefix ``atoll`` happens to accept.
    static bool _nml_int_value(const char* s, long long& out) {
        const char* p = s;
        bool neg = false, any = false;
        while (*p == ' ' || *p == '\t') ++p;
        if (*p == '+' || *p == '-') { neg = (*p == '-'); ++p; }
        long long v = 0;
        for (; *p && *p != '_'; ++p) {
            if (*p == ' ' || *p == '\t') continue;
            if (!_is_digit(*p)) return false;
            any = true;
            v = v * 10 + (*p - '0');
        }
        if (*p == '_') {
            ++p;
            if (!_is_digit(*p)) return false;
            while (_is_digit(*p) || *p == ' ' || *p == '\t') ++p;
            if (*p) return false;
        }
        if (!any) return false;
        out = neg ? -v : v;
        return true;
    }

    // The ONE value at the start of *p*, read by the same end-of-value rule
    // every other scanner here uses (``_value_end``): a blank separates
    // namelist values exactly as a comma does (F2018 10.11.3.3), so a token
    // runs on past a blank only inside quotes.  Scanning to the next comma
    // instead made ``chan = 1   '#1 '    10`` one "token" of ``1   '#1 '
    // 10`` for the INTEGER component, and ``atoll`` read 1 out of that and
    // never saw the rest (measured: gap_dg_namelist_96).
    static std::string _token(char* p) {
        while (*p == ' ' || *p == '\t') ++p;
        char* const start = p;
        char* const end = _value_end(p);
        return _unquote(std::string(start, end - start));
    }

    // Strip one layer of surrounding quotes, if present (the array run's
    // values, whose quotes the whole-line scanner does not remove), and fold
    // a DOUBLED delimiter back into one character: that is how a value which
    // contains the delimiter is written (F2018 12.5.6.8, and the same rule
    // reads it back), so `"a""a"` is the value `a"a`.
    static std::string _unquote(const std::string& s) {
        if (s.size() >= 2 && (s.front() == '\'' || s.front() == '"')
            && s.back() == s.front()) {
            const char q = s.front();
            std::string out;
            for (std::size_t i = 1; i + 1 < s.size(); ++i) {
                if (s[i] == q && i + 2 < s.size() && s[i + 1] == q) ++i;
                out.push_back(s[i]);
            }
            return out;
        }
        return s;
    }

    static std::string _clean_real(const char* s) {
        // Replace Fortran D exponent with E
        std::string r = s;
        size_t dpos = r.find('D');
        if (dpos != std::string::npos) r[dpos] = 'E';
        dpos = r.find('d');
        if (dpos != std::string::npos) r[dpos] = 'e';
        return r;
    }
};

// Convenience entry points
// The DELIM= a connection states for CHARACTER output (F2018 12.5.6.8),
// or the standard's default (QUOTE) when it states none.  ONE reading of the
// setting for namelist output — the same ``unit_info.delim`` list-directed
// output already consults in ``write.h``.
inline char namelist_delimiter(int unit) {
    std::string d;
    if (unit > 0) {
        try { d = f2c::units().get_info(unit).delim; } catch (...) {}
    }
    for (auto& c : d) c = (char)toupper((unsigned char)c);
    if (d == "NONE") return '\0';
    if (d == "APOSTROPHE") return '\'';
    return '"';
}

inline namelist_write_builder write_namelist(int unit, const char* group_name) {
    // A namelist group is defined only for a FORMATTED connection (F2018
    // 12.6.4.8), so an unformatted one is the "bad form" error the builder
    // reports — checked here because this is the one place that knows the
    // unit.
    bool unformatted = false;
    if (unit > 0) {
        try {
            std::string f = f2c::units().get_info(unit).form;
            for (auto& c : f) c = (char)toupper((unsigned char)c);
            unformatted = (f == "UNFORMATTED");
        } catch (...) {}
    }
    FILE* fp = unformatted ? nullptr : f2c::units().get_transfer_fp(unit);
    return namelist_write_builder(fp, group_name, namelist_delimiter(unit),
                                  false, unformatted);
}

inline namelist_read_builder read_namelist(int unit, const char* group_name) {
    FILE* fp = f2c::units().get_transfer_fp(unit, /*for_read=*/true);
    return namelist_read_builder(fp, group_name);
}

// ═══════════════════════════════════════════════════════════════
// NAMELIST through an INTERNAL FILE (F2018 12.6.2.2)
//
// An internal file's "unit" is a CHARACTER object: the records it holds are
// its own characters, and for a CHARACTER ARRAY each ELEMENT is one record
// (in array element order).  A NAMELIST group transfers to/from that file
// exactly as it does to/from an external unit — the group text is the same —
// so both directions are built on the SAME builders, over an in-memory
// stream instead of a unit's FILE*:
//
//   * WRITE formats the group into a reusable memory stream, then places the
//     records: one per element for an array, or — for a scalar, whose single
//     record is the whole object — the records joined by one blank, which is
//     the text gfortran produces (`character(30) :: line` with `n=123` holds
//     `` " &STUFF  N=123        ,  /" ``).
//   * READ assembles the object's characters into a stream (elements joined
//     by the record separator) and hands it to ``fmemopen``, so the reader
//     sees the same line-oriented stream it sees on a unit.
//
// Neither direction re-states a formatting or parsing rule: the group's
// spelling lives in the builders above, in one place.
// ═══════════════════════════════════════════════════════════════

namespace _nml_internal {

// Is this internal-file OBJECT an ARRAY of records, or one record?
//
// ``_nml_is_array_v`` asks for the container contract (``flat_elem`` +
// ``size``), and a CHARACTER value has BOTH: ``fstring``'s ``flat_elem`` is
// its character accessor, not an element of an array of strings.  So the
// scalar CHARACTER spellings must be excluded here by name — the shape
// predicate alone answers "array" for every one of them, and a scalar
// internal file placed as an array of characters would lose its records.
// (The builders' own ``add`` overloads are unaffected: a scalar CHARACTER
// object binds the ``fstring<N>`` overload, which is more specialized than
// the array template.)
template<typename Target>
inline constexpr bool object_is_array_v =
    _nml_is_array_v<Target>
    && !is_fstring_like<std::decay_t<Target>>::value;

// Place a newline-separated record stream into an internal-file OBJECT.
// An ARRAY takes one record per element (truncated to the element's length,
// blank-filled, records past the last element discarded — the same rule
// ``_sprintf_array_distribute`` applies, and it IS that function: a record
// stream is a record stream whatever produced it).  A SCALAR is a single
// record, so the records are joined by one blank and the result is blank-
// padded/truncated to the object's own length.
template<typename Target,
         std::enable_if_t<object_is_array_v<Target>, int> = 0>
inline void place(Target& target, const char* p, size_t n) {
    _sprintf_array_distribute(target, p, n);
}

template<typename Target,
         std::enable_if_t<!object_is_array_v<Target>, int> = 0>
inline void place(Target& target, const char* p, size_t n) {
    std::string rec;
    size_t start = 0;
    for (size_t i = 0; i <= n; ++i) {
        if (i < n && p[i] != '\n') continue;
        if (i == n && start == n) break;      // the stream's final newline
        if (!rec.empty()) rec.push_back(' ');
        rec.append(p + start, i - start);
        start = i + 1;
    }
    const size_t cap = target.capacity();
    // F2018 12.3.2.2: "The number of characters to be written shall not
    // exceed the length of the record."  A namelist group larger than the
    // character variable it is written into is therefore an ERROR, not a
    // silent truncation.
    //
    // The truncation made the failure surface far from its cause: the caller
    // READS the group back from a half-written record, so the damage appears
    // at an unrelated assertion (measured: gap_dg_namelist_69 at -i8, whose
    // 1204-character group went into a 1000-character record and failed at
    // `if (j(1)%c1 /= 36001) STOP 21`).
    //
    // ``runtime_error`` is the runtime's own diagnostic, not a STOP
    // statement, and it exits with the NATIVE compiler's status for this
    // shape (gfortran 2, ifort 24 — see its own comment).  gfortran reports
    // "Fortran runtime error: End of record" for exactly this case, so the
    // two agree in kind and in status.
    if (rec.size() > cap) {
        f2c::runtime_error("End of record (a NAMELIST group was written into "
                           "a character variable shorter than the group)");
    }
    std::memset(target.data(), ' ', cap);
    if (rec.size() < cap) rec.append(cap - rec.size(), ' ');
    std::memcpy(target.data(), rec.data(), cap);
}

// The character content an internal-file READ starts from: an array's
// elements are its records (joined by the record separator), a scalar's
// characters are one record.
template<typename Target,
         std::enable_if_t<object_is_array_v<Target>, int> = 0>
inline std::string text_of(const Target& target) {
    std::string s;
    const int n = (int)target.size();
    for (int i = 0; i < n; ++i) {
        if (i) s.push_back('\n');
        auto&& el = target.flat_elem(i);
        s.append(el.data(), el.capacity());
    }
    return s;
}

template<typename Target,
         std::enable_if_t<!object_is_array_v<Target>, int> = 0>
inline std::string text_of(const Target& target) {
    return std::string(target.data(), target.capacity());
}

} // namespace _nml_internal

// A WRITE of a NAMELIST group into an internal file.  The builder is the
// external one, held over a memory stream; the destructor places the records.
template<typename Target>
struct namelist_internal_write_builder {
    char* _buf = nullptr;
    size_t _size = 0;
    FILE* _fp = nullptr;
    Target& _target;
    // Declared after ``_fp`` because its constructor needs it; the group is
    // written by its own destructor, which runs BEFORE this object closes
    // the stream (members are destroyed in reverse order, and ``flush`` is
    // what ends the group).
    std::unique_ptr<namelist_write_builder> _b;

    namelist_internal_write_builder(Target& t, const char* group_name)
        : _target(t) {
        _fp = open_memstream(&_buf, &_size);
        if (_fp) _b.reset(new namelist_write_builder(_fp, group_name, '"', true));
    }
    ~namelist_internal_write_builder() {
        _b.reset();                    // flushes the stream and the ` /` record
        if (!_fp) return;
        fclose(_fp);                   // finalizes _buf/_size
        _nml_internal::place(_target, _buf, _size);
        std::free(_buf);
    }
    namelist_internal_write_builder(const namelist_internal_write_builder&) = delete;
    namelist_internal_write_builder& operator=(const namelist_internal_write_builder&) = delete;

    // Every object the group names takes the external builder's own overload
    // (scalar, CHARACTER, array, derived-type-expanded leaf): forwarding to it
    // is what keeps ONE spelling of a namelist value.
    template<typename V>
    namelist_internal_write_builder& add(const char* varname, const V& value) {
        if (_b) _b->add(varname, value);
        return *this;
    }
};

// A READ of a NAMELIST group from an internal file: the object's characters
// become the stream the external reader already knows how to consume.
template<typename Target>
struct namelist_internal_read_builder {
    std::string _text;
    FILE* _fp = nullptr;
    Target& _target;
    std::unique_ptr<namelist_read_builder> _b;

    namelist_internal_read_builder(Target& t, const char* group_name)
        : _text(_nml_internal::text_of(t)), _target(t) {
        // ``fmemopen`` in "r" mode: the reader below only ever reads, and the
        // buffer belongs to this object for its whole lifetime.
        _fp = fmemopen(&_text[0], _text.size(), "r");
        if (_fp) _b.reset(new namelist_read_builder(_fp, group_name));
    }
    // The reader's destructor assigns IOSTAT; the stream is closed after it,
    // for the same member-order reason as the write builder's.
    ~namelist_internal_read_builder() {
        _b.reset();
        if (_fp) fclose(_fp);
    }
    namelist_internal_read_builder(const namelist_internal_read_builder&) = delete;
    namelist_internal_read_builder& operator=(const namelist_internal_read_builder&) = delete;

    // A FORWARDING reference, unlike the object overloads behind it: a
    // namelist item may be a HANDLE — ``f2c::nml_rows(...)`` is an rvalue
    // that names the array it stands for — and a ``V&`` parameter refused
    // every such call (measured: gap_dg_namelist_69's internal-file group
    // with ``type(t), pointer :: j(:)``).  Naming *value* as an lvalue here
    // keeps every existing call binding exactly as before.
    template<typename V>
    namelist_internal_read_builder& add(const char* varname, V&& value) {
        if (_b) _b->add(varname, value);
        return *this;
    }
    template<typename V>
    namelist_internal_read_builder& iostat(V&& v) {
        if (_b) _b->iostat(v);
        return *this;
    }
    // The IOMSG= target, forwarded like IOSTAT: an internal file's reader
    // reports a message through the same member the external one does.
    template<typename V>
    namelist_internal_read_builder& iomsg(V&& v) {
        if (_b) _b->iomsg(v);
        return *this;
    }
    // The external reader's two conditions, forwarded: an internal file has
    // records and an end just like a unit (F2018 12.6.2.2), so its END= and
    // IOSTAT= answer the same question the external form does.
    bool was_eof() const { return _b ? _b->was_eof() : true; }
    bool ok() const { return _b ? _b->ok() : false; }
};

template<typename Target,
         std::enable_if_t<!is_common_ref<std::decay_t<Target>>::value, int> = 0>
inline namelist_internal_write_builder<Target>
write_namelist_internal(Target& target, const char* group_name) {
    return namelist_internal_write_builder<Target>(target, group_name);
}

template<typename T>
inline namelist_internal_write_builder<T>
write_namelist_internal(common_ref<T> target, const char* group_name) {
    return namelist_internal_write_builder<T>(static_cast<T&>(target), group_name);
}

template<typename Target,
         std::enable_if_t<!is_common_ref<std::decay_t<Target>>::value, int> = 0>
inline namelist_internal_read_builder<Target>
read_namelist_internal(Target& target, const char* group_name) {
    return namelist_internal_read_builder<Target>(target, group_name);
}

template<typename T>
inline namelist_internal_read_builder<T>
read_namelist_internal(common_ref<T> target, const char* group_name) {
    return namelist_internal_read_builder<T>(static_cast<T&>(target), group_name);
}

} // namespace f2c
