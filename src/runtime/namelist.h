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
#include <cstdio>
#include <cstring>
#include <string>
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
enum class _nml_kind { character, logical, numeric, other };

template<typename T>
constexpr _nml_kind _nml_kind_of() {
    using D = std::decay_t<T>;
    if constexpr (is_fstring_like<D>::value) return _nml_kind::character;
    else if constexpr (is_f2c_logical<D>::value) return _nml_kind::logical;
    else if constexpr (std::is_arithmetic_v<D>
                       || std::is_same_v<D, f2c_c8>
                       || std::is_same_v<D, f2c_c16>) return _nml_kind::numeric;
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
template<typename A, typename = void> struct _nml_rank { static constexpr int value = 1; };
template<typename A>
struct _nml_rank<A, std::void_t<decltype(std::declval<const A&>().dims())>> {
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

// ── NAMELIST Write ──────────────────────────────────────────────
//
// Usage:
//   f2c::write_namelist(unit, "input")
//       .add("n_iter", n_iter)
//       .add("tolerance", tolerance);
//
struct namelist_write_builder {
    FILE* fp;
    namelist_write_builder(FILE* f, const char* gname)
        : fp(f) {
        std::string gn = gname;
        for (auto& c : gn) c = toupper((unsigned char)c);
        fprintf(fp, " &%s\n", gn.c_str());
    }

    ~namelist_write_builder() {
        fprintf(fp, " /\n");
        fflush(fp);
    }

    namelist_write_builder(const namelist_write_builder&) = delete;
    namelist_write_builder& operator=(const namelist_write_builder&) = delete;

    // Integer write
    template<typename T,
        typename std::enable_if<std::is_integral<T>::value, int>::type = 0>
    namelist_write_builder& add(const char* varname, T value) {
        std::string vn = varname;
        for (auto& c : vn) c = toupper((unsigned char)c);
        fprintf(fp, " %s= ", vn.c_str());
        fprintf(fp, F2C_FMT_I4, (int)value);
        fprintf(fp, ",\n");
        return *this;
    }

    // Float/double write
    template<typename T,
        typename std::enable_if<std::is_floating_point<T>::value, int>::type = 0>
    namelist_write_builder& add(const char* varname, T value) {
        std::string vn = varname;
        for (auto& c : vn) c = toupper((unsigned char)c);
        fprintf(fp, " %s= ", vn.c_str());
        fprintf(fp, F2C_FMT_REAL, (f2c_r4)value);
        fprintf(fp, ",\n");
        return *this;
    }

    // fstring write (character variable)
    template<size_t N>
    namelist_write_builder& add(const char* varname, const f2c::fstring<N>& value) {
        std::string vn = varname;
        for (auto& c : vn) c = toupper((unsigned char)c);
        fprintf(fp, " %s=", vn.c_str());
        // Write as space-padded string
        char buf[N + 1] = {};
        std::memcpy(buf, value.data(), N);
        buf[N] = '\0';
        fprintf(fp, "%s", buf);
        fprintf(fp, ",\n");
        return *this;
    }

    // const char* write
    namelist_write_builder& add(const char* varname, const char* value) {
        std::string vn = varname;
        for (auto& c : vn) c = toupper((unsigned char)c);
        fprintf(fp, " %s=%s,\n", vn.c_str(), value);
        return *this;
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
        std::string vn = varname;
        for (auto& c : vn) c = toupper((unsigned char)c);
        fprintf(fp, " %s= %s,\n", vn.c_str(),
                static_cast<bool>(value) ? "T" : "F");
        return *this;
    }

    // Complex write (f2c_c8 / f2c_c16) — `(re,im)`, the form a Fortran list
    // reads back.  COMPLEX is an intrinsic type a namelist group may name
    // (F2018 10.11.2), and like LOGICAL it is neither integral nor floating
    // in C++, so neither scalar overload above can serve it.
    namelist_write_builder& add(const char* varname, f2c_c8 value) {
        std::string vn = varname;
        for (auto& c : vn) c = toupper((unsigned char)c);
        fprintf(fp, " %s= (%.7g,%.7g),\n", vn.c_str(),
                (double)value.r, (double)value.i);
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
        typename T = std::decay_t<decltype(std::declval<A&>().flat_elem(0))>,
        // An array of a derived type never reaches a builder: the emitter
        // expands it into one `add` per leaf component (a CHARACTER/L4/
        // numeric member each), because a namelist knows only intrinsic
        // object values.  Admitted here, the element would fall through to
        // the numeric spelling and fail INSIDE this header with a confusing
        // cast error instead of at the call site as "no matching function".
        std::enable_if_t<_nml_is_array_v<A>
                         && _nml_kind_of<T>() != _nml_kind::other, int> = 0>
    namelist_write_builder& add(const char* varname, const A& value) {
        std::string vn = varname;
        for (auto& c : vn) c = toupper((unsigned char)c);
        fprintf(fp, " %s=", vn.c_str());
        const int n = (int)value.size();
        for (int i = 0; i < n; ++i) {
            if constexpr (_nml_kind_of<T>() == _nml_kind::character) {
                // A CHARACTER element is written padded to its OWN length and
                // nothing more: for a fixed-length element the padding IS the
                // delimiter, so a blank between them would add a character
                // the element does not have (gfortran's own `delim='none'`
                // output for `character(5) :: s(5)` is
                // `s=mon  tue  wed  thu  fri  ,` — five 5-character fields
                // and one closing comma, not six characters per field).
                // Every CHARACTER form this runtime has answers
                // `size()`/`data()` (fstring, fstring_dyn, substr_proxy), so
                // the width is the element's own.
                const std::size_t L = value.flat_elem(i).size();
                std::string sv(value.flat_elem(i).data(), L);
                fprintf(fp, "%s", sv.c_str());
            } else if constexpr (_nml_kind_of<T>() == _nml_kind::logical) {
                fprintf(fp, "%s,", static_cast<bool>(value.flat_elem(i)) ? "T" : "F");
            } else if constexpr (std::is_floating_point_v<T>) {
                fprintf(fp, F2C_FMT_REAL, (f2c_r4)value.flat_elem(i));
                fprintf(fp, ",");
            } else {
                fprintf(fp, F2C_FMT_I4, (int)value.flat_elem(i));
                fprintf(fp, ",");
            }
        }
        // The record closes with the value separator.  The numeric and
        // logical arms already wrote one after every value (a comma is what
        // separates them), so only the CHARACTER arm — whose values the
        // padding separates — needs it here, and it is what makes the
        // record read back as a list the group may continue.
        if constexpr (_nml_kind_of<T>() == _nml_kind::character) {
            fprintf(fp, ",");
        }
        fprintf(fp, "\n");
        return *this;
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
    //: A record that was read but not consumed, served by ``_next_record``
    //: before the stream.  Two things put one here, and both are necessary
    //: for a deck to be read at all: the group HEADER's record, whose tail
    //: may carry the first assignment (``&a x(-4:-2)= -4,-3,-2 /`` — the
    //: whole assignment, not just its first element), and the record in
    //: front of which a value list stopped, because a list ends when the
    //: next record begins a new object designator (F2018 10.11.3.3) and
    //: that record belongs to the next ``add``.
    std::string _pending;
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
                // The rest of the header record is VALUE-LIST text, not part
                // of the header: `&a x(-4:-2)= -4,-3,-2 /` is one record
                // carrying the group name AND an assignment, and dropping the
                // tail made that assignment invisible to the `add` that asks
                // for `x` (the group was found, the object was not, and the
                // read reported the "no such object" error).  Whatever is on
                // this record after the name is therefore kept, not skipped.
                _group_found = true;
                _pending = std::string(p);
                break;
            }
        }
    }

    ~namelist_read_builder() {
        iostat_ptr.assign(error_code);
    }

    namelist_read_builder(const namelist_read_builder&) = delete;
    namelist_read_builder& operator=(const namelist_read_builder&) = delete;

    template<typename T>
    namelist_read_builder& iostat(T& v) {
        iostat_ptr.bind(v);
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

    // Does this record CLOSE the namelist group?  Only `/` does (F2018
    // 10.11.3.3): everything a group says is written between its header and
    // that `/`, and what follows belongs to whatever is read next.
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

    // The ONE record source for every ``add``.  A stashed record is served
    // first (see ``_pending``); nothing else reads the stream, so a record a
    // previous ``add`` declined to consume is still there for the next one.
    bool _next_record(char* buf, std::size_t n) {
        if (!_pending.empty()) {
            std::snprintf(buf, n, "%s", _pending.c_str());
            _pending.clear();
            return true;
        }
        return fgets(buf, (int)n, fp) != nullptr;
    }

    // Does this record BEGIN a new object designator — `name=`, `name =`,
    // `name(i,j) =`?  A namelist value list ends where the next object's
    // assignment begins, whether or not the list's own record ended with a
    // value separator, so this is what decides the end of a continuation.
    // A VALUE never looks like one: a number starts with a digit or a sign,
    // a quoted string with a quote, and a bare `T`/`F` is not followed by
    // `=`.  A leading `&`/`$` (a new group header) is not an object of this
    // group either and ends the list too.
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
        while (*p == ' ' || *p == '\t') ++p;
        if (*p == '(') {                       // subscripts before the `=`
            int depth = 0;
            while (*p && (*p != '\n')) {
                if (*p == '(') ++depth;
                else if (*p == ')') { --depth; if (depth == 0) { ++p; break; } }
                ++p;
            }
            while (*p == ' ' || *p == '\t') ++p;
        }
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
    template<typename T,
        typename std::enable_if<std::is_integral<T>::value, int>::type = 0>
    namelist_read_builder& add(const char* varname, T& value) {
        if (error_code) return *this;
        _subs subs;
        char buf[4096];
        while (_next_record(buf, sizeof(buf))) {
            if (_is_group_end(buf)) break;
            if (_is_comment_line(buf)) continue;
            char* v = _find_assign(buf, varname, subs);
            if (v) {
                value = (T)std::atoll(_clean_real(_token(v).c_str()).c_str());
                return *this;
            }
            // This record is not this object's — it carries another object's
            // assignment — so it is KEPT for whatever the next `add` asks
            // for, not consumed and thrown away.  Consuming it lost the
            // record outright, so an object the data mentions after an
            // absent one was never read at all (measured:
            // gfortran.dg/namelist_58 omits the derived type's first two
            // leaves and states only the third).
            if (_could_be_designator(buf)) {
                _pending = std::string(buf);
                break;
            }
            // No object can claim this record: consume it, do not keep it.
        }
        if (!_group_found) error_code = 1;   // no such group in the stream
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
        char buf[4096];
        while (_next_record(buf, sizeof(buf))) {
            if (_is_group_end(buf)) break;
            if (_is_comment_line(buf)) continue;
            char* v = _find_assign(buf, varname, subs);
            if (v) {
                bool ok = false;
                const bool tv = _nml_logical_token(_token(v).c_str(), ok);
                if (!ok) { error_code = 4; return *this; }
                value = tv;
                return *this;
            }
            if (_could_be_designator(buf)) {
                _pending = std::string(buf);   // another object's record
                break;
            }
            // No object can claim this record: consume it (see above).
        }
        if (!_group_found) error_code = 1;   // no such group in the stream
        return *this;
    }

    // Float/double read
    template<typename T,
        typename std::enable_if<std::is_floating_point<T>::value, int>::type = 0>
    namelist_read_builder& add(const char* varname, T& value) {
        if (error_code) return *this;
        _subs subs;
        char buf[4096];
        while (_next_record(buf, sizeof(buf))) {
            if (_is_group_end(buf)) break;
            if (_is_comment_line(buf)) continue;
            char* v = _find_assign(buf, varname, subs);
            if (v) {
                value = (T)std::atof(_clean_real(_token(v).c_str()).c_str());
                return *this;
            }
            if (_could_be_designator(buf)) {
                _pending = std::string(buf);   // another object's record
                break;
            }
            // No object can claim this record: consume it (see above).
        }
        if (!_group_found) error_code = 2;   // no such group in the stream
        return *this;
    }

    // Complex read (f2c_c8 / f2c_c16) — `(re,im)`, or a bare `re` for a value
    // whose imaginary part is absent (Fortran writes the pair, but a
    // hand-written group may state just the real part).
    namelist_read_builder& add(const char* varname, f2c_c8& value) {
        if (error_code) return *this;
        _subs subs;
        char buf[4096];
        while (_next_record(buf, sizeof(buf))) {
            if (_is_group_end(buf)) break;
            if (_is_comment_line(buf)) continue;
            char* v = _find_assign(buf, varname, subs);
            if (v) {
                f2c_r8 re = 0, im = 0;
                if (!_nml_complex_token(v, re, im)) {
                    error_code = 4;
                    return *this;
                }
                value.r = (f2c_r4)re;
                value.i = (f2c_r4)im;
                return *this;
            }
            if (_could_be_designator(buf)) {
                _pending = std::string(buf);
                break;
            }
        }
        if (!_group_found) error_code = 1;
        return *this;
    }

    namelist_read_builder& add(const char* varname, f2c_c16& value) {
        if (error_code) return *this;
        _subs subs;
        char buf[4096];
        while (_next_record(buf, sizeof(buf))) {
            if (_is_group_end(buf)) break;
            if (_is_comment_line(buf)) continue;
            char* v = _find_assign(buf, varname, subs);
            if (v) {
                f2c_r8 re = 0, im = 0;
                if (!_nml_complex_token(v, re, im)) {
                    error_code = 4;
                    return *this;
                }
                value.r = re;
                value.i = im;
                return *this;
            }
            if (_could_be_designator(buf)) {
                _pending = std::string(buf);
                break;
            }
        }
        if (!_group_found) error_code = 1;
        return *this;
    }

    // fstring read (character scalar)
    template<size_t N>
    namelist_read_builder& add(const char* varname, f2c::fstring<N>& value) {
        if (error_code) return *this;
        _subs subs;
        char buf[4096];
        while (_next_record(buf, sizeof(buf))) {
            if (_is_group_end(buf)) break;
            if (_is_comment_line(buf)) continue;
            char* v = _find_assign(buf, varname, subs);
            if (v) {
                value = _unquote(_token(v)).c_str();
                return *this;
            }
            if (_could_be_designator(buf)) {
                _pending = std::string(buf);   // another object's record
                break;
            }
            // No object can claim this record: consume it (see above).
        }
        if (!_group_found) error_code = 3;   // no such group in the stream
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
        typename T = std::decay_t<decltype(std::declval<A&>().flat_elem(0))>,
        // Same constraint as the WRITE overload, for the same reason: a
        // derived-type array is the emitter's to expand, and an unexpanded
        // one must fail at the call site rather than inside this header.
        std::enable_if_t<_nml_is_array_v<A>
                         && _nml_kind_of<T>() != _nml_kind::other, int> = 0>
    namelist_read_builder& add(const char* varname, A& value) {
        if (error_code) return *this;
        bool any = false;
        int cursor = -1;                    // -1: this object's assignment not seen
        char buf[4096];
        for (;;) {
            if (!_next_record(buf, sizeof(buf))) break;
            if (_is_group_end(buf)) {
                // The `/` closes the group: it is NOT part of the value list,
                // and a later `add` must still see it.
                _pending = std::string(buf);
                break;
            }
            if (_is_comment_line(buf)) continue;   // skipped, not an object
            char* p = nullptr;
            if (cursor < 0) {
                _subs subs;
                p = _find_assign(buf, varname, subs);
                if (!p) {
                    // Another object's record: kept for the next `add`, so it
                    // can still find it.  A record no object can claim is
                    // consumed instead — keeping it would have every `add`
                    // read it again and the reader never advance (see
                    // ``_could_be_designator``).
                    if (_could_be_designator(buf)) {
                        _pending = std::string(buf);
                        break;
                    }
                    continue;
                }
                any = true;
                const int start = _start_slot(value, subs);
                if (start == -2) continue;  // designator form not modelled
                if (start < 0) { error_code = 3; return *this; }
                cursor = start;
            } else {
                // The list is running: it ends at the record that begins the
                // NEXT object's assignment, and that record belongs to the
                // next `add`.
                if (_begins_designator(buf)) {
                    _pending = std::string(buf);
                    break;
                }
                p = buf;
            }
            cursor = _fill_run(value, p, cursor);
            if (cursor >= (int)value.size()) break;     // object filled
            if (!_record_continues(buf)) break;         // list ended here
        }
        // Not mentioned by the data: unchanged, and not an error while the
        // GROUP itself was there (see ``_group_found``).
        if (!any && !_group_found) error_code = 3;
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
    };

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
    template<typename A>
    static int _start_slot(const A& value, const _subs& subs) {
        if (subs.n == 0) return 0;
        if (subs.n == _nml_rank_v<A>)
            return _nml_slot_of(value, subs.idx, subs.n);
        return -2;
    }

    // Write the values on ONE record into *value* from slot *cursor*, and
    // return the slot after the last one written.  A value is a quoted or
    // blank-delimited character string, a `T`/`F` logical, or a numeric
    // token; a `k*value` repeat writes k of them.  A token that is not a
    // value of the element type ENDS the list: the rest of the record is not
    // this object's (a stray word is not a zero the source never wrote).
    template<typename A>
    static int _fill_run(A& value, char* p, int cursor) {
        using T = std::decay_t<decltype(value.flat_elem(0))>;
        const int n = (int)value.size();
        while (cursor < n) {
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
                for (int r = 0; r < repeat && cursor < n; ++r, ++cursor)
                    value.flat_elem(cursor) = s.c_str();
            } else {
                const std::string tok = _value_token(p);
                T v{};
                if (!_nml_value_of(tok, v)) break;
                for (int r = 0; r < repeat && cursor < n; ++r, ++cursor)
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
    static bool _nml_complex_token(char* p, f2c_r8& re, f2c_r8& im) {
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
    static char* _find_assign(char* buf, const char* name, _subs& subs) {
        subs.n = 0;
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
            if (*q != '=') continue;                   // not an assignment
            ++q;
            while (*q == ' ' || *q == '\t') ++q;
            return q;
        }
        return nullptr;
    }

    // The one value at the start of *p*: a quoted string (quotes stripped) or
    // a blank-terminated token.  The token ends at a comma, the end of the
    // record, or a `/` that closes the namelist group.
    static std::string _token(char* p) {
        while (*p == ' ' || *p == '\t') ++p;
        if (*p == '\'' || *p == '"') {
            char quote = *p++;
            char* end = strchr(p, quote);
            return end ? std::string(p, end - p) : std::string(p);
        }
        char* end = p;
        while (*end && *end != ',' && *end != '\n' && *end != '/') ++end;
        char* e = end;
        while (e > p && (e[-1] == ' ' || e[-1] == '\t')) --e;
        return std::string(p, e - p);
    }

    // Strip one layer of surrounding quotes, if present (the array run's
    // values, whose quotes the whole-line scanner does not remove).
    static std::string _unquote(const std::string& s) {
        if (s.size() >= 2 && (s.front() == '\'' || s.front() == '"')
            && s.back() == s.front())
            return s.substr(1, s.size() - 2);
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
inline namelist_write_builder write_namelist(int unit, const char* group_name) {
    FILE* fp = f2c::units().get_fp(unit);
    return namelist_write_builder(fp, group_name);
}

inline namelist_read_builder read_namelist(int unit, const char* group_name) {
    FILE* fp = f2c::units().get_fp(unit);
    return namelist_read_builder(fp, group_name);
}

} // namespace f2c
