// ═══════════════════════════════════════════════════════════════
// alforce runtime — Unified I/O builder API
//
// Fortran I/O statements are mapped to chainable C++ builders:
//
//   Fortran                         → C++
//   ─────────────────────────────────────────────────────────
//   OPEN(10, FILE='x.txt')          → f2c::open(10).file("x.txt");
//   OPEN(10, FILE='x.txt',          → f2c::open(10).file("x.txt")
//        STATUS='OLD')                     .status("OLD");
//   CLOSE(10)                       → f2c::close(10);
//   CLOSE(10, STATUS='DELETE')      → f2c::close(10).status("DELETE");
//   REWIND(10)                      → f2c::rewind(10);
//   BACKSPACE(10)                   → f2c::backspace(10);
//   ENDFILE(10)                     → f2c::endfile(10);
//   WRITE(10, '(A)') 'Hello'        → f2c::write(10, "(A)"), "Hello";
//   READ(10, '(I5)') num            → f2c::read(10, "(I5)"), num;
//   INQUIRE(FILE='x.txt', EXIST=ex) → f2c::inquire_file("x.txt").exist(ex);
//
// Each builder stores its parameters via chainable methods;
// the destructor executes the actual I/O operation.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include "write.h"         // ISO_FORTRAN_ENV IOSTAT codes (iostat_end/e_or)
#include "unit_manager.h"
#include "stop.h"          // f2c::stop — an unhandled EOF terminates (see ~read_builder)
#include <cstring>
#include <cstdlib>
#include <cerrno>
#include <string>
#include <mutex>
#include <unordered_map>
#include <vector>

namespace f2c {

// ISO_FORTRAN_ENV preconnected I/O units (F2018 13.8.2): ERROR_UNIT is the
// standard error output (unit 0), OUTPUT_UNIT / INPUT_UNIT are the default
// output / input (6 / 5 — the gfortran/ifort values this runtime implements
// in the write/read unit dispatch).  The NAMES record that mapping; generated
// code does not reference them, because a named constant is a VALUE, not an
// object — the transpiler emits the unit's value at each use site (see
// src/intrinsics.py INTRINSIC_MODULE_CONSTANT_VALUES).
constexpr f2c_i4 error_unit  = 0;
constexpr f2c_i4 output_unit = 6;
constexpr f2c_i4 input_unit  = 5;

// ISO_FORTRAN_ENV IOSTAT codes (IOSTAT_END / IOSTAT_EOR) are declared in
// write.h: both I/O sides produce them (the READ paths here, the
// internal-WRITE record-overflow path there), and this header includes it.

// IS_IOSTAT_END(I) / IS_IOSTAT_EOR(I) — F2018 16.9.98/99: true iff the
// argument IS the processor's end-of-file / end-of-record IOSTAT value.
// Both take INTEGER of any kind and return a DEFAULT LOGICAL, so they are
// templates like the IEEE predicates in intrinsics.h.  They live here rather
// than in intrinsics.h because the IOSTAT values they answer about are
// produced here — the two must be read together.
template<typename T>
inline f2c_l4 is_iostat_end(T i) {
    return f2c_l4(i == static_cast<T>(iostat_end) ? F2C_LOGICAL_TRUE_4 : 0);
}

template<typename T>
inline f2c_l4 is_iostat_eor(T i) {
    return f2c_l4(i == static_cast<T>(iostat_eor) ? F2C_LOGICAL_TRUE_4 : 0);
}

// Forward declarations needed by this header
template<typename Func, typename T> struct implied_do;

// ── Format conversion: Fortran → scanf ────────────────────────
// Use platform-appropriate format specifiers.
// On LP64 (Linux/Mac), int64_t = long → %ld.
// On LLP64 (Windows),  int64_t = long long → %lld.

// Append an unsigned integer in decimal to a std::string without the
// allocation that "std::to_string(n)" + string-concat temporaries cause.
// Called in the hot format-parsing loops below (fortran_format_to_scanf /
// the read parse), which run on every format-cache miss.
inline void _append_uint(std::string& s, unsigned v) {
    char buf[12];
    char* e = buf + sizeof(buf);
    char* w = e;
    do { *--w = (char)('0' + v % 10); v /= 10; } while (v);
    s.append(w, (size_t)(e - w));
}
// Ew.dEe / Dw.dEe / Gw.dEe / ESw.dEe / ENw.dEe: the `E<digits>` suffix is the
// descriptor's own EXPONENT DIGIT COUNT (F2018 13.7.2.3), not a following E
// descriptor.  BOTH read-side parsers must consume it — the scanf translation
// below and the spec counter (_parse_record_breaks) — or it becomes a phantom
// data item that shifts every later field: `2(G10.4E2,1X)` counted 12 specs
// for 8 items (measured, gap_dg_past_eor).  The write-side translator already
// consumes it (fortran_format_to_printf's E arm).
inline void _ffmt_skip_exp_width(const char*& p) {
    if ((*p == 'E' || *p == 'e') && p[1] >= '0' && p[1] <= '9') {
        p++;
        while (*p >= '0' && *p <= '9') p++;
    }
}
// Translate one format level's edit descriptors, advancing `p` past the
// level's closing ')' (or to the end of the format).  A repeated group
// `n(...)` is expanded n times, as the Fortran format processor does.  The
// read side derives its spec count AND its record-break map from this
// translation, so counting a group once leaves n_specs short of the format's
// data descriptors: every item past the first group then falls into format
// reversion ('(3(2x,i4/)/3(3x,i6/))' in arrayio_1/2/6 read six values from a
// two-spec list).
inline void _ffmt_translate_level(const char*& p, std::string& result,
                                  const std::string& int_fmt,
                                  const char* fmt_base = nullptr) {
    while (*p && *p != ')') {
        // Fortran format processor ignores blanks between edit descriptors
        while (*p == ' ') p++;
        if (!*p || *p == ')') break;
        if (*p == ',') { p++; continue; }
        if (*p == '/') { p++; continue; }
        if (*p == ':') { p++; continue; }
        int repeat = 0;
        while (*p >= '0' && *p <= '9') { repeat = repeat * 10 + (*p - '0'); p++; }
        if (repeat == 0) repeat = 1;
        bool unlimited = false;
        if (*p == '*') { unlimited = true; p++; }
        char c = *p;
        if (!c || c == ')' || c == ',') break;
        if (c == '(') {
            // A repeated group.  An unlimited group `*(...)` is driven by
            // format reversion — one pass here, exactly as
            // _parse_record_breaks counts it.
            ++p;
            const char* body_start = p;
            const int reps = unlimited ? 1 : repeat;
            for (int r = 0; r < reps; ++r) {
                p = body_start;
                _ffmt_translate_level(p, result, int_fmt, fmt_base);
            }
            if (*p == ')') ++p;
            continue;
        }
        switch (c) {
            case 'I': case 'i':
                { int w = 0; p++; while (*p == ' ') p++;
                  while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                  if (w == 0) w = 12;
                  for (int r = 0; r < repeat; r++) { result += '%'; _append_uint(result, (unsigned)w); result += int_fmt[1] == 'l' ? "ld" : "d"; }
                }
                break;
            case 'F': case 'f': case 'E': case 'e': case 'D': case 'd':
                // DT is the DEFINED-I/O edit descriptor (F2018 13.7.6), not
                // the D one: `DT [iotype] [(v_list)]`.  It consumes ONE data
                // item, so it takes a spec of its own — the item loop is what
                // checks that the item can actually be transferred by it.
                if ((c == 'D' || c == 'd') && toupper((unsigned char)p[1]) == 'T') {
                    p += 2;
                    // optional iotype: a character literal, or a bare name
                    while (*p == ' ') p++;
                    if (*p == '\'' || *p == '"') {
                        char q = *p++;
                        while (*p && *p != q) p++;
                        if (*p) p++;
                    } else {
                        while (*p && (std::isalnum((unsigned char)*p) || *p == '_')) p++;
                    }
                    // optional (v_list)
                    while (*p == ' ') p++;
                    if (*p == '(' ) {
                        int dep = 0;
                        while (*p) {
                            if (*p == '(') dep++;
                            else if (*p == ')') { if (--dep == 0) { p++; break; } }
                            p++;
                        }
                    }
                    for (int r = 0; r < repeat; r++) result += "%dt";
                    break;
                }
                p++;  // skip the descriptor letter itself
                { int w = 0, d = 0; while (*p == ' ') p++;
                  // ES/EN edit descriptors (ESw.d / ENw.d) carry an S/N
                  // prefix between the letter and the field width; skip it
                  // before scanning the width (mirrors the write-side
                  // translation in write.h).
                  if ((c == 'E' || c == 'e') && *p &&
                      (toupper((unsigned char)*p) == 'S' ||
                       toupper((unsigned char)*p) == 'N'))
                      p++;
                  while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                  if (*p == '.') { p++; while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); p++; } }
                  _ffmt_skip_exp_width(p);
                  if (w == 0) w = 12;
                  // Use %wlf for scanf. The decimal count is stored separately
                  // in the spec string using a custom suffix: %wlf_DEC
                  for (int r = 0; r < repeat; r++) { result += '%'; _append_uint(result, (unsigned)w); result += "lf_"; _append_uint(result, (unsigned)d); }
                }
                break;
            case 'A': case 'a':
                { int w = 0; p++; while (*p == ' ') p++;
                  while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                  for (int r = 0; r < repeat; r++) {
                    if (w == 0) result += "%c";  // no width: read to end of record
                    else { result += '%'; _append_uint(result, (unsigned)w); result += 'c'; }
                  }
                }
                break;
            case 'L': case 'l':
                // Lw carries a field width exactly like Aw, and the width has
                // to survive into _spec_widths: the reader takes the field's
                // first non-blank character (T/t/F/f, with '.' skipped so the
                // .TRUE./.FALSE. spellings work).  Emitting bare "%d" dropped
                // the width AND asked scanf for an integer, so the field was
                // never converted — `(A10,L2)` over "SGEMV     T ..." left the
                // logical at 0.  The 'l' in "%<w>lc" also keeps the spec out
                // of the A-format branch below (both end in 'c').
                { int w = 0; p++; while (*p == ' ') p++;
                  while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                  for (int r = 0; r < repeat; r++) {
                    result += '%'; _append_uint(result, (unsigned)w); result += "lc";
                  }
                }
                break;
            case 'X': case 'x': p++; break;
            // Tn / TLn / TRn position the record cursor; they emit no scanf
            // conversion, but their ARGUMENT must be consumed here or the
            // digits are read as the next descriptor's repeat count and the
            // ',' that follows ends this whole walk (`(A,T1,A)` emitted ONE
            // conversion — gap_dg_fmt_t_2).  The cursor move itself is
            // applied by the reader from `_spec_tab_col` / `_spec_x_skip`;
            // this translator only keeps the two parsers in step.
            case 'T': case 't':
                { p++;
                  if (*p == 'L' || *p == 'l' || *p == 'R' || *p == 'r') p++;
                  while (*p == ' ') p++;
                  while (*p >= '0' && *p <= '9') p++;
                }
                break;
            case 'B': case 'b': case 'O': case 'o': case 'Z': case 'z':
                // Bw / Ow / Zw — the RADIX edit descriptors (F2008 10.7.2.3,
                // and the B/O/Z input forms gfortran implements): the field
                // is read as a binary / octal / hexadecimal digit string.
                // BN/BZ are MODIFIERS, not data descriptors, so they are
                // told apart by the letter that follows (the write-side
                // translation makes the same distinction).
                //
                // The spec carries the radix as its LAST character
                // ("%<w>lb" / "%<w>lo" / "%<w>lz"), which is where the
                // reader takes it from: scanf itself has no such
                // conversion, and the reader converts from the field text
                // rather than through scanf.
                {
                    char _c = (char)toupper((unsigned char)c);
                    if (_c == 'B' && p[1] &&
                        (toupper((unsigned char)p[1]) == 'N' ||
                         toupper((unsigned char)p[1]) == 'Z')) {
                        p += 2;   // BN / BZ: blank interpretation, no data
                        break;
                    }
                    int w = 0;
                    p++; while (*p == ' ') p++;
                    while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                    if (*p == '.') { p++; while (*p >= '0' && *p <= '9') p++; }
                    char _radix = (_c == 'B' ? 'b' : (_c == 'O' ? 'o' : 'z'));
                    for (int r = 0; r < repeat; r++) {
                        result += '%'; _append_uint(result, (unsigned)w);
                        result += 'l'; result += _radix;
                    }
                }
                break;
            case 'G': case 'g':
                { int w = 0, d = 0; p++; while (*p == ' ') p++;
                  while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                  if (*p == '.') { p++; while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); p++; } }
                  _ffmt_skip_exp_width(p);
                  for (int r = 0; r < repeat; r++) { result += '%'; _append_uint(result, (unsigned)w); result += '.'; _append_uint(result, (unsigned)d); result += "lg"; }
                }
                break;
            default: p++; break;
        }
    }
}

inline std::string fortran_format_to_scanf(const char* fmt) {
    // No format string means a default-kind INTEGER read.  The caller's own
    // type decides the specifier — f2c_i4 is int32_t, f2c_i8 is int64_t.
    if (!fmt || !*fmt) return "%d";
    std::string result;
    // Each edit descriptor expands to a %-spec ~2-4x its Fortran text, so
    // reserve ahead to avoid reallocation during the repeated appends below.
    result.reserve(std::strlen(fmt) * 3 + 8);
    // Integer scanf specifier.  f2c_i4 (int32_t) and f2c_i8 (int64_t) are
    // distinct types, so the 8-byte form is selected per type below rather
    // than from a build-time default-kind macro.
    const std::string int_fmt = "%d";
    const char* p = fmt;
    if (*p == '(') p++;
    _ffmt_translate_level(p, result, int_fmt, fmt);
    return result;
}

// ═══════════════════════════════════════════════════════════════
// OPEN builder
// ═══════════════════════════════════════════════════════════════

// Fortran ignores leading/trailing blanks in OPEN/INQUIRE FILE= names
// (space-padded CHARACTER variables).  Shared by open_builder and
// inquire_file_builder so both statements agree on the effective path.
// NUL bytes (e.g. from an uninitialized zero-filled fstring<N>) terminate
// the effective name, mirroring the c_str() semantics of the C runtime.
inline void trim_filename(std::string& name) {
    name.assign(name.c_str());  // truncate at first NUL
    size_t start = name.find_first_not_of(' ');
    if (start == std::string::npos) { name.clear(); return; }
    size_t end = name.find_last_not_of(' ');
    name = name.substr(start, end - start + 1);
}

struct open_builder {
    int unit;
    std::string filename_;
    std::string status_ = "UNKNOWN";
    std::string access_   = "SEQUENTIAL";
    std::string form_;
    std::string blank_;
    std::string position_;
    std::string action_;
    std::string delim_;
    std::string sign_;
    std::string decimal_;
    std::string pad_;
    // RECL= is a scalar-int-expr (F2018 R1209): a 64-bit value is
    // legal and necessary (``recl=12345678901_8``, gap_dg_large_recl),
    // and the connection stores it as int64_t.
    int64_t recl_ = 0;
    iostat_var iostat_ptr_;
    // NEWUNIT= target: assigned in exec() only when the connection succeeded.
    f2c::detail::int_sink newunit_ptr_;
    bool use_newunit_ = false;
    bool has_file_ = false;
    bool _executed = false;
    bool _ok = true;

    explicit open_builder(int u) : unit(u) {}
    open_builder(const open_builder&) = delete;
    open_builder& operator=(const open_builder&) = delete;

    template<typename T>
    open_builder& iostat(T&& v) { iostat_ptr_.bind(v); return *this; }

    // newunit: auto-assign a free unit number (Fortran NEWUNIT= specifier).
    // Start above the preconnected console units (0/5/6, see
    // UnitManager::is_preconnected) and any low units a program may have
    // opened explicitly, with headroom for hand-picked units.
    // NEWUNIT's target is the file's default INTEGER (f2c_i4 or f2c_i8).
    //
    // The variable is assigned only when the OPEN SUCCEEDS (F2018 12.5.6.4:
    // "the unit ... is connected").  Assigning it here — before the
    // connection exists — left a failed OPEN (STATUS='OLD' on a missing
    // file) reporting a unit number, so a caller's "if (un /= 0)" saw a
    // value for a unit that was never connected.
    template<typename V>
    open_builder& newunit(V&& v) {
        newunit_ptr_.bind(v);
        use_newunit_ = true;
        return *this;
    }

    // Store filename with automatic trim (Fortran space-padded strings)
    open_builder& file(const char* f) {
        has_file_ = true;
        if (f) {
            filename_ = f;
            trim_filename(filename_);
        }
        return *this;
    }

    // Overload for std::string — what `f2c::trim(...)` returns.
    //
    // `open(unit=n, file=trim(name))` is ordinary corpus code (NASTRAN-95's
    // `nastran.f90` opens eight units that way), and TRIM returns
    // `std::string`.  Without this overload that expression has no match:
    // `const char*` needs `.c_str()` and `fstring<N>`/`fstring_view` are not
    // constructed from a `std::string` implicitly.  Same gap, same fix, as
    // the COMMON-CHARACTER `trim` forwarder in common.h.
    open_builder& file(const std::string& s) {
        has_file_ = true;
        filename_ = s;
        trim_filename(filename_);
        return *this;
    }

    // Overload for all runtime CHARACTER scalar types (fstring<N>,
    // fstring_dyn, substr_proxy<S>, fortran_char, char_component_ref) —
    // handles non-null-terminated space-padded/deferred-length strings so
    // implicit operator const char*() cannot fall through to file(const char*)
    // and read past the buffer with strlen.
    template<typename S, std::enable_if_t<is_f2c_char_scalar_v<S>, int> = 0>
    open_builder& file(const S& s) {
        return file(fstring_view(detail::char_scalar_data(s), detail::char_scalar_len(s)));
    }

    // Overload for fstring_view — CHARACTER*(*) assumed-length dummy
    // argument (F2018 R1209: FILE= is a scalar-default-char-expr, so a
    // dummy argument of any length is legal here).  Same trim semantics
    // as the fstring<N> overload above; null view → empty filename
    // (mirrors the close_builder / inquire_file_builder overloads).
    open_builder& file(const fstring_view& s) {
        has_file_ = true;
        if (s.data()) filename_.assign(s.data(), s.capacity());
        trim_filename(filename_);
        return *this;
    }

    open_builder& status(const char* s) { status_ = s ? s : "";   return *this; }
    open_builder& status(const std::string& s) { status_ = s; return *this; }

    // Overload for all runtime CHARACTER scalar types — Fortran strings are
    // not NUL-terminated; STATUS= values are compared with trailing blanks
    // ignored (same pattern as the file() overload above).
    template<typename S, std::enable_if_t<is_f2c_char_scalar_v<S>, int> = 0>
    open_builder& status(const S& s) {
        return status(fstring_view(detail::char_scalar_data(s), detail::char_scalar_len(s)));
    }

    // Overload for fstring_view — CHARACTER*(*) assumed-length dummy
    // argument (F2018 R1209: STATUS= is a scalar-default-char-expr, so a
    // dummy argument of any length is legal here).  Same trailing-blank
    // handling as the fstring<N> overload above; null view → empty status
    // (mirrors the close_builder fstring_view overload).
    open_builder& status(const fstring_view& s) {
        if (s.data()) status_.assign(s.data(), s.capacity());
        while (!status_.empty() && status_.back() == ' ') status_.pop_back();
        return *this;
    }
    // ── Char-expr specifier storage ────────────────────────────────
    // ACCESS=, FORM=, BLANK=, POSITION=, ACTION=, DELIM=, PAD= are all
    // scalar-default-char-expr (F2018 R1209): the value may be a quoted
    // literal (const char*), a CHARACTER variable (fstring<N>) or an
    // assumed-length dummy (fstring_view).  CHARACTER values are
    // space-padded and not NUL-terminated; trailing blanks are stripped
    // before storage — mirroring the status() overloads so value
    // comparisons in open_unit() ("APPEND", "READWRITE", ...) match.
    static void store_spec(std::string& dst, const std::string& s) {
        dst = s;
        while (!dst.empty() && dst.back() == ' ') dst.pop_back();
    }
    template<typename S, std::enable_if_t<is_f2c_char_scalar_v<S>, int> = 0>
    static void store_spec(std::string& dst, const S& s) {
        store_spec(dst, fstring_view(detail::char_scalar_data(s), detail::char_scalar_len(s)));
    }
    static void store_spec(std::string& dst, const fstring_view& s) {
        if (s.data()) dst.assign(s.data(), s.capacity());
        while (!dst.empty() && dst.back() == ' ') dst.pop_back();
    }
    static void store_spec(std::string& dst, const char* s) {
        dst = s ? s : "";
    }

    open_builder& access(const char* a) { store_spec(access_, a); return *this; }
    open_builder& access(const std::string& s) { store_spec(access_, s); return *this; }
    template<typename S, std::enable_if_t<is_f2c_char_scalar_v<S>, int> = 0>
    open_builder& access(const S& s) { store_spec(access_, s); return *this; }
    open_builder& access(const fstring_view& s) { store_spec(access_, s); return *this; }
    open_builder& form(const char* f) { store_spec(form_, f); return *this; }
    open_builder& form(const std::string& s) { store_spec(form_, s); return *this; }
    template<typename S, std::enable_if_t<is_f2c_char_scalar_v<S>, int> = 0>
    open_builder& form(const S& s) { store_spec(form_, s); return *this; }
    open_builder& form(const fstring_view& s) { store_spec(form_, s); return *this; }
    open_builder& blank(const char* b) { store_spec(blank_, b); return *this; }
    open_builder& blank(const std::string& s) { store_spec(blank_, s); return *this; }
    template<typename S, std::enable_if_t<is_f2c_char_scalar_v<S>, int> = 0>
    open_builder& blank(const S& s) { store_spec(blank_, s); return *this; }
    open_builder& blank(const fstring_view& s) { store_spec(blank_, s); return *this; }
    open_builder& position(const char* p) { store_spec(position_, p); return *this; }
    open_builder& position(const std::string& s) { store_spec(position_, s); return *this; }
    template<typename S, std::enable_if_t<is_f2c_char_scalar_v<S>, int> = 0>
    open_builder& position(const S& s) { store_spec(position_, s); return *this; }
    open_builder& position(const fstring_view& s) { store_spec(position_, s); return *this; }
    open_builder& action(const char* a) { store_spec(action_, a); return *this; }
    open_builder& action(const std::string& s) { store_spec(action_, s); return *this; }
    template<typename S, std::enable_if_t<is_f2c_char_scalar_v<S>, int> = 0>
    open_builder& action(const S& s) { store_spec(action_, s); return *this; }
    open_builder& action(const fstring_view& s) { store_spec(action_, s); return *this; }
    open_builder& delim(const char* d) { store_spec(delim_, d); return *this; }
    open_builder& delim(const std::string& s) { store_spec(delim_, s); return *this; }
    template<typename S, std::enable_if_t<is_f2c_char_scalar_v<S>, int> = 0>
    open_builder& delim(const S& s) { store_spec(delim_, s); return *this; }
    open_builder& delim(const fstring_view& s) { store_spec(delim_, s); return *this; }
    // SIGN= (F2018 12.5.6.8): 'PLUS', 'SUPPRESS' or 'PROCESSOR_DEFINED'.
    open_builder& sign(const char* s) { store_spec(sign_, s); return *this; }
    open_builder& sign(const std::string& s) { store_spec(sign_, s); return *this; }
    template<typename S, std::enable_if_t<is_f2c_char_scalar_v<S>, int> = 0>
    open_builder& sign(const S& s) { store_spec(sign_, s); return *this; }
    open_builder& sign(const fstring_view& s) { store_spec(sign_, s); return *this; }
    // DECIMAL= (F2018 12.5.6.7): 'POINT' (default) or 'COMMA'.
    open_builder& decimal(const char* d) { store_spec(decimal_, d); return *this; }
    open_builder& decimal(const std::string& s) { store_spec(decimal_, s); return *this; }
    template<typename S, std::enable_if_t<is_f2c_char_scalar_v<S>, int> = 0>
    open_builder& decimal(const S& s) { store_spec(decimal_, s); return *this; }
    open_builder& decimal(const fstring_view& s) { store_spec(decimal_, s); return *this; }
    open_builder& pad(const char* p) { store_spec(pad_, p); return *this; }
    open_builder& pad(const std::string& s) { store_spec(pad_, s); return *this; }
    template<typename S, std::enable_if_t<is_f2c_char_scalar_v<S>, int> = 0>
    open_builder& pad(const S& s) { store_spec(pad_, s); return *this; }
    open_builder& pad(const fstring_view& s) { store_spec(pad_, s); return *this; }
    open_builder& recl(int64_t r)       { recl_ = r;     return *this; }

    /// Execute the OPEN eagerly and return success.  Mirrors the
    /// rewind/backspace builders so an ERR= branch can check the result
    /// before the temporary builder is destroyed (the destructor only runs
    /// the OPEN as a fallback for plain statements without ERR=).
    bool exec() {
        if (_executed) return _ok;
        _executed = true;
        // Resolve Fortran default for FORM:
        //   - ACCESS='DIRECT' → default 'UNFORMATTED'
        //   - Otherwise → default 'FORMATTED'
        if (has_file_ && filename_.empty()) {
            std::string _s = status_;
            for (auto& _c : _s) _c = toupper((unsigned char)_c);
            if (_s != "SCRATCH") {
                _ok = false;
                if (iostat_ptr_.is_bound()) iostat_ptr_.assign(5001);
                return false;
            }
        }
        const char* _form = !form_.empty() ? form_.c_str()
                           : (strcasecmp(access_.c_str(), "DIRECT") == 0
                                  ? "UNFORMATTED" : "FORMATTED");
        if (use_newunit_) {
            _ok = units().open_newunit(unit, filename_.empty() ? "" : filename_.c_str(),
                                       access_.c_str(), _form, status_.c_str(),
                                       action_.empty() ? nullptr : action_.c_str(),
                                       blank_.empty() ? nullptr : blank_.c_str(),
                                       position_.empty() ? nullptr : position_.c_str(),
                                       recl_,
                                       delim_.empty() ? nullptr : delim_.c_str(),
                                       pad_.empty() ? nullptr : pad_.c_str(),
                                       sign_.empty() ? nullptr : sign_.c_str(),
                                       decimal_.empty() ? nullptr : decimal_.c_str());
        } else {
            _ok = units().open_unit(unit, filename_.empty() ? "" : filename_.c_str(),
                                    access_.c_str(), _form, status_.c_str(),
                                    action_.empty() ? nullptr : action_.c_str(),
                                    blank_.empty() ? nullptr : blank_.c_str(),
                                    position_.empty() ? nullptr : position_.c_str(),
                                    recl_,
                                    delim_.empty() ? nullptr : delim_.c_str(),
                                    pad_.empty() ? nullptr : pad_.c_str(),
                                    sign_.empty() ? nullptr : sign_.c_str(),
                                    decimal_.empty() ? nullptr : decimal_.c_str());
        }
        if (_ok && newunit_ptr_.bound()) newunit_ptr_.assign(unit);
        if (iostat_ptr_.is_bound()) {
            if (!_ok) {
                // OPEN failed: set iostat based on status
                std::string _s = status_;
                for (auto& _c : _s) _c = toupper((unsigned char)_c);
                if (_s == "NEW") {
#ifdef F2C_COMPILER_GFORTRAN
                    iostat_ptr_.assign(17);        // file exists (gfortran: 17)
#else
                    iostat_ptr_.assign(10);        // file exists (ifort: 10)
#endif
                }
                else if (_s == "OLD") {
#ifdef F2C_COMPILER_GFORTRAN
                    iostat_ptr_.assign(2);         // file not found (gfortran: 2)
#else
                    iostat_ptr_.assign(29);        // file not found (ifort: 29)
#endif
                }
                else iostat_ptr_.assign(5001);      // general error
            } else {
                iostat_ptr_.assign(0);
            }
        }
        return _ok;
    }

    ~open_builder() {
        if (!_executed) {
            exec();
        }
    }
};

inline open_builder open(int unit) {
    return open_builder(unit);
}

// Overload without unit — for use with newunit() which assigns unit dynamically
inline open_builder open() {
    return open_builder(0);
}

// ═══════════════════════════════════════════════════════════════
// CLOSE builder
// ═══════════════════════════════════════════════════════════════
struct close_builder {
    int unit;
    std::string status_;
    mutable iostat_var iostat_ptr_;
    iomsg_var iomsg_ptr_;
    bool _executed = false;
    bool _ok = true;

    explicit close_builder(int u) : unit(u) {}
    close_builder(const close_builder&) = delete;
    close_builder& operator=(const close_builder&) = delete;

    close_builder& status(const char* s) { status_ = s ? s : ""; return *this; }
    close_builder& status(const std::string& s) {
        status_ = s;
        while (!status_.empty() && status_.back() == ' ') status_.pop_back();
        return *this;
    }

    // Overload for all runtime CHARACTER scalar types — Fortran strings are
    // not NUL-terminated; STATUS= values are compared with trailing blanks
    // ignored (same pattern as the open_builder file()/status() overloads).
    template<typename S, std::enable_if_t<is_f2c_char_scalar_v<S>, int> = 0>
    close_builder& status(const S& s) {
        return status(fstring_view(detail::char_scalar_data(s), detail::char_scalar_len(s)));
    }

    // Overload for fstring_view — CHARACTER*(*) assumed-length dummy
    // argument (F2018 R1209: STATUS= is a scalar-default-char-expr, so a
    // dummy argument of any length is legal here).  Same trailing-blank
    // handling as the fstring<N> overload above; null view → empty status
    // (mirrors the const char* overload and inquire_file_builder).
    close_builder& status(const fstring_view& s) {
        if (s.data()) status_.assign(s.data(), s.capacity());
        while (!status_.empty() && status_.back() == ' ') status_.pop_back();
        return *this;
    }

    template<typename T>
    close_builder& iostat(T&& v) { iostat_ptr_.bind(v); return *this; }

    template<typename S>
    close_builder& iomsg(S&& s) {
        iomsg_ptr_.bind(s);
        return *this;
    }

    bool exec() {
        if (_executed) return _ok;
        _executed = true;
        // F2018 12.5.6: a negative unit number is only valid when assigned
        // by NEWUNIT= (open_newunit assigns positive units, though a mixed-
        // build unit could theoretically be connected).  Reject unconnected
        // negative units instead of reporting IOSTAT=0 (gap_dg_pr119502).
        if (unit < 0 && !units().is_connected_live(unit)) {
            iostat_ptr_.assign(5002);
            iomsg_ptr_.assign("Bad unit number in CLOSE statement");
            _ok = false;
            return false;
        }
        units().close_unit(unit, status_.empty() ? nullptr : status_.c_str());
        iostat_ptr_.assign(0);
        _ok = true;
        return _ok;
    }

    ~close_builder() {
        if (!_executed) {
            exec();
        }
    }
};

inline close_builder close(int unit) {
    return close_builder(unit);
}

// ═══════════════════════════════════════════════════════════════
// REWIND builder
// ═══════════════════════════════════════════════════════════════
struct rewind_builder {
    int unit;
    int err_label = 0;
    iostat_var iostat_ptr;
    iomsg_var iomsg_ptr;
    bool _executed = false;
    bool _ok = true;

    explicit rewind_builder(int u) : unit(u) {}
    rewind_builder(const rewind_builder&) = delete;
    rewind_builder& operator=(const rewind_builder&) = delete;

    rewind_builder& err(int lbl) { err_label = lbl; return *this; }
    template<typename T>
    rewind_builder& iostat(T&& v) { iostat_ptr.bind(v); return *this; }
    template<typename S>
    rewind_builder& iomsg(S&& s) {
        iomsg_ptr.bind(s);
        return *this;
    }

    bool _run() {
        // REWIND is undefined on a DIRECT connection (F2018 12.5.3.3): a
        // direct file has no "beginning" in the sequential sense, and the
        // reference compiler refuses the statement with its own message.
        try {
            auto& _i = units().get_info(unit);
            if (_i.is_open && strcasecmp(_i.access.c_str(), "DIRECT") == 0) {
                iostat_ptr.assign(5002);
                iomsg_ptr.assign(
                    "Cannot REWIND a file opened for DIRECT access ");
                return false;
            }
        } catch (...) {}
        bool ok = units().rewind_unit(unit);
        if (iostat_ptr.is_bound()) iostat_ptr.assign(ok ? 0 : 5001);
        return ok;
    }

    /// Execute rewind silently and return success.
    bool exec() {
        if (_executed) return _ok;
        _executed = true;
        _ok = _run();
        return _ok;
    }

    ~rewind_builder() {
        if (!_executed) {
            _ok = _run();
        }
    }
};

inline rewind_builder rewind(int unit) {
    return rewind_builder(unit);
}

// ═══════════════════════════════════════════════════════════════
// BACKSPACE builder
// ═══════════════════════════════════════════════════════════════
struct backspace_builder {
    int unit;
    int err_label = 0;
    iostat_var iostat_ptr;
    iomsg_var iomsg_ptr;
    bool _executed = false;
    bool _ok = true;

    explicit backspace_builder(int u) : unit(u) {}
    backspace_builder(const backspace_builder&) = delete;
    backspace_builder& operator=(const backspace_builder&) = delete;

    backspace_builder& err(int lbl) { err_label = lbl; return *this; }
    template<typename T>
    backspace_builder& iostat(T&& v) { iostat_ptr.bind(v); return *this; }
    template<typename S>
    backspace_builder& iomsg(S&& s) {
        iomsg_ptr.bind(s);
        return *this;
    }

    bool _run() {
        // BACKSPACE is undefined on a DIRECT connection (F2018 12.5.3.3),
        // and an UNFORMATTED stream has no records to back over (its
        // position is a byte offset, not a record sequence).  A FORMATTED
        // stream IS positionable (measured: gfortran allows it).
        try {
            auto& _i = units().get_info(unit);
            if (_i.is_open && strcasecmp(_i.access.c_str(), "DIRECT") == 0) {
                iostat_ptr.assign(5001);
                iomsg_ptr.assign(
                    "Cannot BACKSPACE a file opened for DIRECT access");
                return false;
            }
            if (_i.is_open && _i.is_stream && _i.is_unformatted) {
                iostat_ptr.assign(5001);
                iomsg_ptr.assign(
                    "Cannot BACKSPACE an unformatted stream file");
                return false;
            }
        } catch (...) {}
        bool ok = units().backspace_unit(unit);
        if (iostat_ptr.is_bound()) iostat_ptr.assign(ok ? 0 : 5001);
        return ok;
    }

    /// Execute backspace silently and return success.
    bool exec() {
        if (_executed) return _ok;
        _executed = true;
        _ok = _run();
        return _ok;
    }

    ~backspace_builder() {
        if (!_executed) {
            _ok = _run();
        }
    }
};

inline backspace_builder backspace(int unit) {
    return backspace_builder(unit);
}

// ═══════════════════════════════════════════════════════════════
// ENDFILE builder
// ═══════════════════════════════════════════════════════════════
struct endfile_builder {
    int unit;
    iostat_var iostat_ptr;
    iomsg_var iomsg_ptr;
    bool _executed = false;
    bool _ok = true;
    explicit endfile_builder(int u) : unit(u) {}
    endfile_builder(const endfile_builder&) = delete;
    endfile_builder& operator=(const endfile_builder&) = delete;

    template<typename T>
    endfile_builder& iostat(T&& v) { iostat_ptr.bind(v); return *this; }
    template<typename S>
    endfile_builder& iomsg(S&& s) {
        iomsg_ptr.bind(s);
        return *this;
    }

    bool _run() {
        // ENDFILE is undefined on a DIRECT connection (F2018 12.5.3.3):
        // a direct file has no endfile record.
        try {
            auto& _i = units().get_info(unit);
            if (_i.is_open && strcasecmp(_i.access.c_str(), "DIRECT") == 0) {
                iostat_ptr.assign(5001);
                iomsg_ptr.assign(
                    "Cannot perform ENDFILE on a file opened for DIRECT access");
                return false;
            }
        } catch (...) {}
        units().endfile_unit(unit);
        if (iostat_ptr.is_bound()) iostat_ptr.assign(0);
        return true;
    }

    bool exec() {
        if (_executed) return _ok;
        _executed = true;
        _ok = _run();
        return _ok;
    }

    ~endfile_builder() {
        if (!_executed) { _ok = _run(); }
    }
};

inline endfile_builder endfile(int unit) {
    return endfile_builder(unit);
}

// ═══════════════════════════════════════════════════════════════
// FLUSH — Fortran CALL FLUSH([unit]) → fflush(fp)
// ═══════════════════════════════════════════════════════════════
inline void flush() {
    units().flush_all_unf_bufs();
    std::fflush(nullptr);
}
inline void flush(int unit) {
    units().flush_unf_buf(unit);  // FLUSH must observe buffered records too
    FILE* fp = units().get_fp(unit);
    if (fp) fflush(fp);
}

// ═══════════════════════════════════════════════════════════════
// FGETC / FPUTC / FTELL / UNLINK — gfortran's streaming extensions
// ═══════════════════════════════════════════════════════════════
//
// Single-character streaming I/O on a Fortran unit, plus its byte offset and
// the file-removal call.  gfortran serves these from `_gfortran_fgetc_i4_sub`
// / `_gfortran_fputc_i4_sub` / `_gfortran_ftell_i8_sub` /
// `_gfortran_unlink_i4_sub`; the `fortran_` prefix on the first three is a
// collision guard, because this runtime calls the stdio functions of those
// names unqualified (see intrinsics.FORTRAN_INTRINSIC_TO_C).
//
// The observable contract is gfortran's, and every part of it is asserted by
// the fixtures:
//
//   * a unit that is not connected is a RESULT, never a crash — FGETC/FPUTC
//     report status -1, FTELL reports -1 (`call fgetc(12,s,st)` on unit 12,
//     which was never opened);
//   * FGETC assigns the ONE character it read to the whole CHARACTER
//     argument, blank-padded to the argument's declared length (`s` becomes
//     "a    "); at end-of-file it assigns the EMPTY string, i.e. blanks the
//     argument, while a unit that is not connected leaves it alone;
//     (measured against gfortran, both cases);
//   * FPUTC writes only the FIRST character of its CHARACTER argument, so the
//     trailing blanks of ``"3 "`` do not reach the file;
//   * STATUS is optional, and 0 means success.
//
// The bytes go through the same FILE* the WRITE/READ builders use, so a
// REWIND before a FGETC lands on the first byte the last WRITE produced.

// FGETC(UNIT, C [, STATUS]) — read one character.  gfortran also accepts the
// deprecated FUNCTION form in a legacy-source dialect (`st = fgetc(10,s)`),
// so the two-argument form RETURNS the status and a caller that wants the
// STATUS out-parameter uses the three-argument overload.
// STATUS is the caller's own INTEGER, addressed through a template rather than
// forced to one width: under ``-fdefault-integer-8`` a default INTEGER is
// ``f2c_i8``, so a fixed ``f2c_i4&`` could not bind the variable the fixture
// passes (gap_dg_fgetc_1 does not compile in the 8-byte configuration
// otherwise).  The value written is -1 or 0, which is the same in both.
template <size_t N, typename T>
inline f2c_i4 fortran_fgetc(f2c_i4 unit, f2c::fstring<N>& c, T& status) {
    FILE* fp = units().get_fp(unit);
    if (fp == nullptr) {
        status = -1;
        return status;
    }
    if (UnitInfo* inf = units().find_info(unit)) {
        inf->flush_pending_output(fp);
        inf->invalidate_fmt_read_cache();
    }
    const int ch = fgetc(fp);
    if (ch == EOF) {
        // End-of-file BLANKS the argument; a unit that is not connected (the
        // branch above) leaves it as it was.  Both are measured, and they
        // differ: gfortran assigns the empty string here, blank-padded to the
        // declared length, and returns early without touching C when no unit
        // is found.
        c = "";
        status = -1;
        return status;
    }
    // ``fstring::operator=(char)`` blanks the whole object and puts the
    // character in position 1 — the cf_strcpy the gfortran helper performs.
    c = static_cast<char>(ch);
    status = 0;
    return status;
}

template <size_t N>
inline f2c_i4 fortran_fgetc(f2c_i4 unit, f2c::fstring<N>& c) {
    f2c_i4 status = 0;
    return fortran_fgetc(unit, c, status);
}

template <size_t N, typename T>
inline f2c_i4 fortran_fgetc(f2c_i4 unit, common_ref<f2c::fstring<N>> c, T&& status) {
    return fortran_fgetc(unit, static_cast<f2c::fstring<N>&>(c), status);
}

template <size_t N>
inline f2c_i4 fortran_fgetc(f2c_i4 unit, common_ref<f2c::fstring<N>> c) {
    return fortran_fgetc(unit, static_cast<f2c::fstring<N>&>(c));
}

// FPUTC(UNIT, C [, STATUS]) — write the first character of C.  A CHARACTER
// literal may arrive as a plain C string (``call fputc(10,"2",st)``), so the
// pointer form is an overload rather than a conversion.
template <size_t N, typename T>
inline f2c_i4 fortran_fputc(f2c_i4 unit, const f2c::fstring<N>& c, T& status) {
    FILE* fp = units().get_fp(unit);
    if (fp == nullptr) {
        status = -1;
        return status;
    }
    if (UnitInfo* inf = units().find_info(unit))
        inf->invalidate_position_cache();
    status = (fputc(c.data()[0], fp) == EOF) ? -1 : 0;
    return status;
}

template <typename T>
inline f2c_i4 fortran_fputc(f2c_i4 unit, const char* c, T& status) {
    FILE* fp = units().get_fp(unit);
    if (fp == nullptr) {
        status = -1;
        return status;
    }
    if (UnitInfo* inf = units().find_info(unit))
        inf->invalidate_position_cache();
    status = (fputc(c[0], fp) == EOF) ? -1 : 0;
    return status;
}

template <size_t N>
inline f2c_i4 fortran_fputc(f2c_i4 unit, const f2c::fstring<N>& c) {
    f2c_i4 status = 0;
    return fortran_fputc(unit, c, status);
}

inline f2c_i4 fortran_fputc(f2c_i4 unit, const char* c) {
    f2c_i4 status = 0;
    return fortran_fputc(unit, c, status);
}

template <size_t N, typename T>
inline f2c_i4 fortran_fputc(f2c_i4 unit, const common_ref<f2c::fstring<N>>& c, T&& status) {
    return fortran_fputc(unit, static_cast<const f2c::fstring<N>&>(c), status);
}

template <size_t N>
inline f2c_i4 fortran_fputc(f2c_i4 unit, const common_ref<f2c::fstring<N>>& c) {
    return fortran_fputc(unit, static_cast<const f2c::fstring<N>&>(c));
}

// FTELL(UNIT, OFFSET) — the unit's current byte offset, -1 when the unit is
// not connected.  OFFSET is INTEGER(8) in every gfortran fixture; the kind
// the caller declares is the kind the ABI slot has, so the entry takes the
// TEMPLATE and writes through it rather than forcing one width.  gfortran
// also accepts the deprecated zero-argument-extra function form
// (``if (ftell(10) /= 0)``), which is the one-argument overload.
template <typename T>
inline void fortran_ftell(f2c_i4 unit, T& offset) {
    FILE* fp = units().get_fp(unit);
    if (fp != nullptr) {
        if (UnitInfo* inf = units().find_info(unit))
            inf->flush_pending_output(fp);
    }
    offset = (fp == nullptr) ? static_cast<T>(-1)
                             : static_cast<T>(std::ftell(fp));
}

inline f2c_i8 fortran_ftell(f2c_i4 unit) {
    f2c_i8 offset = 0;
    fortran_ftell(unit, offset);
    return offset;
}

// ISATTY(UNIT) — GNU/ifort extension: true iff UNIT is connected to a
// terminal device.  Mirrors libgfortran's isatty_l4: an unconnected unit
// returns false without error.  Templated on UNIT's integer kind so default
// INTEGER under -i8 binds without narrowing.
template <typename T>
inline f2c_l4 fortran_isatty(T unit) {
    FILE* fp = units().get_fp(static_cast<int>(unit));
    if (fp == nullptr) {
        return f2c_l4(0);
    }
    return f2c_l4(::isatty(fileno(fp)) != 0 ? F2C_LOGICAL_TRUE_4 : 0);
}

// FSTAT(UNIT, SARRAY [, STATUS]) — GNU/IFPORT extension: fill rank-1 integer
// array SARRAY with POSIX stat(2) fields for the file connected to UNIT.
// Elements 1..12 match both GNU gfortran (13 elements) and Intel IFPORT
// (12 elements); element 13 (st_blocks) is written when SARRAY has at least
// 13 elements.  Returns 0 on success or nonzero errno on failure, leaving
// SARRAY untouched on failure.  Uses the `fortran_` prefix so unqualified
// POSIX `fstat(fd, &st)` calls inside `namespace f2c` remain unambiguous.
template <typename U, typename Arr>
inline f2c_i4 fortran_fstat(U unit, Arr&& sarray) {
    const int u = static_cast<int>(unit);
    units().flush_unf_buf(u);
    FILE* fp = units().get_fp(u);
    if (fp == nullptr) {
        return static_cast<f2c_i4>(EBADF);
    }
    std::fflush(fp);
    const int fd = fileno(fp);
    if (fd < 0) {
        return static_cast<f2c_i4>(EBADF);
    }
    struct stat sb;
    if (UnitInfo* inf = units().find_info(static_cast<int>(unit)))
        inf->flush_pending_output(fp);
    if (::fstat(fd, &sb) != 0) {
        const int err = errno;
        return static_cast<f2c_i4>(err != 0 ? err : EBADF);
    }
    const int64_t vals[13] = {
        static_cast<int64_t>(sb.st_dev),
        static_cast<int64_t>(sb.st_ino),
        static_cast<int64_t>(sb.st_mode),
        static_cast<int64_t>(sb.st_nlink),
        static_cast<int64_t>(sb.st_uid),
        static_cast<int64_t>(sb.st_gid),
        static_cast<int64_t>(sb.st_rdev),
        static_cast<int64_t>(sb.st_size),
        static_cast<int64_t>(sb.st_atime),
        static_cast<int64_t>(sb.st_mtime),
        static_cast<int64_t>(sb.st_ctime),
#if defined(_WIN32)
        static_cast<int64_t>(-1),
        static_cast<int64_t>(-1),
#else
        static_cast<int64_t>(sb.st_blksize),
        static_cast<int64_t>(sb.st_blocks),
#endif
    };
    const int n = static_cast<int>(sarray.size());
    const int lb = static_cast<int>(sarray.lbound(0));
    const int count = n < 13 ? n : 13;
    using Elem = typename detail::unwrap_common_ref<std::decay_t<decltype(sarray(lb))>>::type;
    for (int i = 0; i < count; ++i) {
        sarray(lb + i) = static_cast<Elem>(vals[i]);
    }
    return f2c_i4(0);
}

template <typename U, typename Arr, typename S>
inline f2c_i4 fortran_fstat(U unit, Arr&& sarray, S&& status) {
    using SE = typename detail::unwrap_common_ref<std::decay_t<S>>::type;
    const f2c_i4 st = fortran_fstat(unit, sarray);
    status = static_cast<SE>(st);
    return st;
}

template <typename U, typename T>
inline f2c_i4 fortran_fstat(U unit, common_ref<T> sarray) {
    return fortran_fstat(unit, static_cast<T&>(sarray));
}

template <typename U, typename T, typename S>
inline f2c_i4 fortran_fstat(U unit, common_ref<T> sarray, S& status) {
    return fortran_fstat(unit, static_cast<T&>(sarray), status);
}

// UNLINK(FILE [, STATUS]) — remove FILE.  STATUS is 0 on success and the
// nonzero errno the removal failed with otherwise, which is what gfortran's
// `_gfortran_unlink_i4_sub` reports.  It is templated for the same reason
// FGETC's is: a default INTEGER is 8 bytes under -fdefault-integer-8.
template <typename T>
inline void unlink(const char* file, T& status) {
    std::string name(file);
    trim_filename(name);
    status = (std::remove(name.c_str()) == 0) ? 0 : errno;
}

inline void unlink(const char* file) {
    f2c_i4 status = 0;
    unlink(file, status);
}

template <size_t N, typename T>
inline void unlink(const f2c::fstring<N>& file, T& status) {
    std::string name(file.data(), file.size());
    trim_filename(name);  // a character variable is blank-padded, not NUL-ended
    status = (std::remove(name.c_str()) == 0) ? 0 : errno;
}

template <size_t N>
inline void unlink(const f2c::fstring<N>& file) {
    f2c_i4 status = 0;
    unlink(file, status);
}

template <size_t N, typename T>
inline void unlink(const common_ref<f2c::fstring<N>>& file, T&& status) {
    unlink(static_cast<const f2c::fstring<N>&>(file), status);
}

template <size_t N>
inline void unlink(const common_ref<f2c::fstring<N>>& file) {
    unlink(static_cast<const f2c::fstring<N>&>(file));
}

// ── Parsed-read-format cache ──
// READ statements with the same literal format repeat constantly (e.g.
// fornum_ parsing "12" one digit at a time with "(I1)", or a bulk-data
// loop re-reading with one format).  The formatted-read parse-once block
// (BN/BZ+P-scale scan + _parse_format_specs + _parse_record_breaks) runs
// per READ statement and is a pure function of the format text, so its
// output is memoized here keyed by the format — the read-side analog of the
// write format cache in write.h.  Bounded so generated/dynamic formats
// cannot grow it without limit.
struct ParsedReadFmt {
    std::vector<int> r_decimals;
    std::vector<int> spec_widths;
    std::vector<std::string> r_specs;
    std::vector<char> spec_record_break;
    std::vector<int> spec_x_skip;
    //: Absolute target column (0-based) a Tn descriptor positions to before
    //: the spec at that index; -1 when the position is not absolute.
    std::vector<int> spec_tab_col;
    int n_specs = 0;
    int reversion_start = 0;
    int blank_mode = 0;
    int scale_factor = 0;
};
namespace read_fmt_detail {
    inline std::unordered_map<std::string, ParsedReadFmt>& rfm_cache() {
        thread_local std::unordered_map<std::string, ParsedReadFmt> c;
        return c;
    }
    inline const ParsedReadFmt* rfm_find(const char* fmt) {
        if (!fmt) return nullptr;
        thread_local std::string last_fmt;
        thread_local const ParsedReadFmt* last_val = nullptr;
        if (last_val && last_fmt == fmt) return last_val;
        auto& c = rfm_cache();
        auto it = c.find(fmt);
        if (it == c.end()) return nullptr;
        last_fmt.assign(fmt);
        last_val = &it->second;
        return last_val;
    }
    inline void rfm_store(const char* fmt, ParsedReadFmt&& in) {
        if (!fmt) return;
        auto& c = rfm_cache();
        if (c.size() < 4096)
            c.emplace(fmt, std::move(in));
    }
    // Cheap "does this format contain any data edit descriptor?" predicate.
    // The destructor's record-boundary fixup needs this per READ statement to
    // decide "empty format → the READ consumed a whole record" from "data
    // format → probe for mid-record stop".  Doing it via
    // fortran_format_to_scanf(fmt).empty() re-ran the whole string-building
    // translation every statement (a top cost on format-heavy decks), so it
    // is memoized here alongside the parse cache.
    inline std::unordered_map<std::string, bool>& rfm_dataless() {
        thread_local std::unordered_map<std::string, bool> c;
        return c;
    }
    inline bool fmt_is_dataless(const char* fmt) {
        if (!fmt) return true;
        thread_local std::string last_fmt;
        thread_local bool has_last = false;
        thread_local bool last_ans = false;
        if (has_last && last_fmt == fmt) return last_ans;
        {
            auto& d = rfm_dataless();
            auto it = d.find(fmt);
            if (it != d.end()) {
                last_fmt.assign(fmt);
                has_last = true;
                last_ans = it->second;
                return it->second;
            }
        }
        // Scan the Fortran format for a data edit descriptor — the exact set
        // fortran_format_to_scanf emits specs for (I/F/E/D/A/L/G/B/O/Z).
        // Everything else (X, H, T, P, BN/BZ, /, :, quotes, $, literals) is
        // not data, so a format with only those reads no values (its READ
        // merely advances a record).
        bool has_data = false;
        const char* p = fmt;
        if (*p == '(') p++;
        while (*p && *p != ')') {
            while (*p == ' ') p++;
            if (!*p || *p == ')') break;
            if (*p == ',' || *p == '/' || *p == ':' || *p == '$') { p++; continue; }
            if (*p == '\'' || *p == '"') {           // hollerith / literal text
                char q = *p++; while (*p && *p != q) p++;
                if (*p) p++;
                continue;
            }
            // Optional sign then repeat count, then the descriptor letter.
            if (*p == '+' || *p == '-') p++;
            while (*p >= '0' && *p <= '9') p++;
            if (!*p || *p == ')' || *p == ',') break;
            char c = (char)toupper((unsigned char)*p);
            // BN / BZ are blank-interpretation MODIFIERS, not the BINARY
            // descriptor Bw; the p[1] guard keeps the scan from reading
            // past the terminating NUL.
            if (c == 'B' && p[1] &&
                (toupper((unsigned char)p[1]) == 'N' ||
                 toupper((unsigned char)p[1]) == 'Z')) {
                p += 2;   // BN / BZ blank modifier — not a data descriptor
                continue;
            }
            // DT is the defined-I/O descriptor: one data item.
            if (c == 'D' && toupper((unsigned char)p[1]) == 'T') {
                has_data = true;
                break;
            }
            if (c == 'I' || c == 'F' || c == 'E' || c == 'D' ||
                c == 'A' || c == 'L' || c == 'G' ||
                c == 'B' || c == 'O' || c == 'Z') {
                has_data = true;
                break;
            }
            p++;  // X/H/T/P/unknown — not data, continue
        }
        {
            auto& d = rfm_dataless();
            if (d.size() < 4096)
                d.emplace(fmt, !has_data);
        }
        return !has_data;
    }
}
// Public cache helpers (parity with write.h's fmt_parse_cache_find /
// fmt_parse_cache_store).  No try_get variant: a cache hit must alias the
// node-stable entry (never deep-copy its vectors) — see the _cached_rfmt
// accessors in read_builder.
inline const ParsedReadFmt* read_fmt_cache_find(const char* fmt) {
    return read_fmt_detail::rfm_find(fmt);
}
inline void read_fmt_cache_store(const char* fmt, ParsedReadFmt&& in) {
    read_fmt_detail::rfm_store(fmt, std::move(in));
}

// ═══════════════════════════════════════════════════════════════
// Fortran numeric input token → C numeric form
//
// Fortran accepts two numeric spellings C's `strtod`/`fscanf` do not:
//
//   * a `D`/`d` exponent letter   0.1000D+01  (every LAPACK `.in` file
//     spells DOUBLE PRECISION this way)
//   * an omitted exponent letter  2.5+1       (the sign IS the exponent,
//     F2018 13.7.2.3.2)
//
// Leaving them unhandled is not merely a wrong value: feeding `D+01` to
// `fscanf("%lf")` makes the conversion stop at `D`, and a failed `fscanf`
// conversion consumes NOTHING, so the stream never advances.  A driver
// loop of the shape `READ N; IF (N.EQ.0) GOTO 70; ...; GOTO 10`
// (`dchkbl.f`, `dchkba.f`, ...) then never sees its sentinel and spins
// forever — the observed eddN hang: `dgebal_` called 141,495 times with
// N stuck at 5 while the pure-Fortran build finished in 0.00s.
//
// The processor's own NaN / Infinity spellings.
//
// A REAL input value may be written in the processor's own form (F2018
// 13.10.3.2 for list-directed input), and both reference processors' form is
// C's: `NAN`, `NAN(<n-char-sequence>)`, `INF`, `INFINITY`, case-insensitive,
// with an optional leading sign.  These are the exact spellings `strtod`
// itself accepts, so recognising them here is a matter of passing the token
// THROUGH this normalizer rather than converting it — the digit scan below
// finds no digit in `nan` and returns nullptr, and the value then read as
// 0.0 (gap_dg_nan_3 / gap_dg_nan_6).
//
// Measured on gfortran 15.2, `read(str,*) r`:
//
//   ACCEPTED (iostat 0): nan NAN -nan +nan inf INF infinity inFiniTY -inf
//                        +inf nan(abc) NAN(123) NAN()
//   REJECTED (iostat /= 0, value untouched): infin nanx infx nan( infinityy
//
// — i.e. exactly strtod's grammar: the optional parenthesised sequence must
// be CLOSED, and nothing may follow the matched word.  The trailing-junk
// check in `parse_fortran_number` is what enforces the second half, so this
// helper only has to return the end of the spelling it recognised.
//
// Returns the end of the spelling, or nullptr when *tok* does not begin one.
inline const char* _nan_or_inf_end(const char* tok) {
    auto ci = [](char c, char w) {
        return std::toupper(static_cast<unsigned char>(c)) == w;
    };
    const char* p = tok;
    if (*p == '+' || *p == '-') ++p;
    const char* q = nullptr;
    if (ci(p[0], 'N') && ci(p[1], 'A') && ci(p[2], 'N')) {
        q = p + 3;
        if (*q == '(') {
            const char* close = q + 1;
            while (*close && *close != ')') ++close;
            if (*close != ')') return nullptr;   // unclosed — not this spelling
            q = close + 1;
        }
    } else if (ci(p[0], 'I') && ci(p[1], 'N') && ci(p[2], 'F')) {
        q = p + 3;
        if (ci(q[0], 'I') && ci(q[1], 'N') && ci(q[2], 'I')
                && ci(q[3], 'T') && ci(q[4], 'Y')) {
            q += 5;
        }
    } else {
        return nullptr;
    }
    return q;
}

// Returns the end of the numeric text, or nullptr when *tok* does not
// start a number.
inline const char* fortran_number_to_c(const char* tok, char* out,
                                       size_t cap) {
    // A NaN/Infinity spelling is already C syntax, so it passes through
    // verbatim (see _nan_or_inf_end).
    if (const char* ni = _nan_or_inf_end(tok)) {
        const size_t len = static_cast<size_t>(ni - tok);
        if (len + 1 > cap) return nullptr;
        std::memcpy(out, tok, len);
        out[len] = '\0';
        return ni;
    }
    size_t o = 0;
    const char* p = tok;
    if ((*p == '+' || *p == '-') && o + 1 < cap) out[o++] = *p++;
    bool seen_digit = false;
    while (*p >= '0' && *p <= '9') {
        seen_digit = true;
        if (o + 1 < cap) out[o++] = *p;
        ++p;
    }
    if (*p == '.') {
        if (o + 1 < cap) out[o++] = *p;
        ++p;
        while (*p >= '0' && *p <= '9') {
            seen_digit = true;
            if (o + 1 < cap) out[o++] = *p;
            ++p;
        }
    }
    if (!seen_digit) return nullptr;
    // Exponent: `E`/`e` (C already), `D`/`d` (Fortran), `Q`/`q` (the
    // -fdec vendor extension: measured gfortran reads "1.0q0" as 1.0), or a
    // bare sign directly after the mantissa (`2.5+1` == 2.5e1).
    const char* mantissa_end = p;
    if (*p == 'E' || *p == 'e' || *p == 'D' || *p == 'd'
            || *p == 'Q' || *p == 'q') {
        if (o + 1 < cap) out[o++] = 'E';
        ++p;
        if (*p == '+' || *p == '-') {
            if (o + 1 < cap) out[o++] = *p;
            ++p;
        }
        while (*p >= '0' && *p <= '9') {
            if (o + 1 < cap) out[o++] = *p;
            ++p;
        }
    } else if (*p == '+' || *p == '-') {
        if (o + 1 < cap) out[o++] = 'E';
        if (o + 1 < cap) out[o++] = *p;
        ++p;
        while (*p >= '0' && *p <= '9') {
            if (o + 1 < cap) out[o++] = *p;
            ++p;
        }
    }
    out[o < cap ? o : cap - 1] = '\0';
    // A `D`/`d`/sign that yielded no exponent digits is not part of the
    // number: give those characters back to the caller.
    if (o > 0 && (out[o - 1] == 'E' || out[o - 1] == '+'
                  || out[o - 1] == '-')) {
        size_t drop = 1;
        if (o >= 2 && out[o - 2] == 'E') drop = 2;
        o -= drop;
        out[o] = '\0';
        return mantissa_end;
    }
    return p;
}

// ── r*c and r* repeat counts (F2018 13.10.3.2) ────────────────────────
//
// A list-directed value list may write a value as ``r*c``: the value ``c``
// repeated ``r`` times, and ``r*`` (no c) is ``r`` NULL values — slots that
// leave their item unchanged.  The count REPLACES the value in the input, so
// the item sequence still has one entry per value it denotes; ``2*4.0``
// therefore feeds two items, not one.
//
// One repeat is pending at a time and it lives on the READER (not on the
// parse of a single item), because the counts span items: the item that
// introduces ``2*4.0`` takes the first 4.0, the NEXT item takes the second.
// ``c`` is re-read from the repeat's own text — a repeat is a value, not a
// prefix, so it must parse exactly as the bare token would have.
struct list_repeat {
    long remaining = 0;     // items still owed from this repeat
    bool is_null = false;   // ``r*`` — those items are nulls, not values
    std::string value;      // the text of ``c`` (empty when is_null)
    // A ``/`` ended the value list (F2018 13.10.3.2): every remaining item of
    // THIS statement is a null, and nothing further is read — the record's
    // tail is discarded by ~read_builder.
    bool ended = false;
};

// Split ``tok`` into (count, value-text) when it carries an ``r*c``/``r*``
// repeat (F2008 10.10.2 / F2018 13.10.3.2).  Returns true iff a valid
// positive repeat prefix ``r*`` (including ``1*``) was stripped; otherwise
// returns false and leaves ``count = 1``, ``is_null = false``, ``value = tok``.
// Only a positive DECIMAL count is a repeat; a ``*`` anywhere else (the
// assumed-size marker inside a dimension, a stray asterisk) or a zero/negative
// count is left in the value for the ordinary parse to reject, which is what
// makes malformed input visible.
inline bool split_list_repeat(const char* tok, long& count,
                              std::string& value, bool& is_null) {
    count = 1;
    is_null = false;
    value = tok;
    const char* star = nullptr;
    for (const char* p = tok; *p; ++p) {
        if (*p == '*') { star = p; break; }
    }
    if (star == nullptr || star == tok) return false;
    for (const char* p = tok; p < star; ++p) {
        if (*p < '0' || *p > '9') return false;   // not a count: leave it alone
    }
    long n = std::strtol(std::string(tok, star - tok).c_str(), nullptr, 10);
    if (n <= 0) return false;
    count = n;
    value.assign(star + 1);
    is_null = value.empty();
    // A BLANK-padded trailing part is the same value: `2* 4.0` is illegal
    // (the blank ends the token) but `2*4.0 ` tokenizes without the blank.
    while (!value.empty() && (value.back() == ' ' || value.back() == '\t'))
        value.pop_back();
    return true;
}

// Skip blanks, then read one list-directed token into *tok*.  Returns
// false on a failed conversion (nothing consumed — NOT an end-of-file
// indicator; the caller decides), true otherwise.  Any failing input is
// consumed so the stream always advances: a list-directed read edits a
// value from the next record, so a malformed token costs that record.
//
// The leading skip crosses RECORD boundaries as well as blanks: a
// list-directed READ that exhausts the current record continues into the
// next one (that is how `READ(10,*) r1` / `READ(10,*) r2` reads one value
// per record).  Stopping at '\n' would hand the newline back as the next
// token and fail the read — the regression this comment pins.
// DECIMAL= (F2018 R1215) as the list-directed tokenizer sees it.
//
// The setting swaps two characters' roles, and nothing else:
//
//   DECIMAL=   value separator   decimal point
//   'POINT'    ,                 .              (the default)
//   'COMMA'    ;                 ,
//
// So under 'COMMA' a comma is part of a NUMBER ("3,5" is 3.5) and `;`
// separates values, while under 'POINT' the comma separates and `;` is
// ordinary data in a CHARACTER value and a bad character in a numeric one.
// Measured on gfortran 15.2: a list-directed read of "33;44" into a
// CHARACTER gives "33;44", of "33,44" gives "33", and with DECIMAL='comma'
// "a;b c" still gives "a;b" while "33,44" is 5010
// ("Comma not allowed as separator with DECIMAL='comma'").
//
// The tokenizer has no access to the statement's builder, so the mode is
// published as this flag, set by the reader around its list-directed parse.
inline bool& list_decimal_comma() {
    static thread_local bool comma = false;
    return comma;
}

// Byte-stream adapter for list-directed input.  Plain stdio connections read
// through FILE*; adopted Fortran-runtime connections read via pread() at a
// tracked logical offset so the shared kernel file offset stays untouched
// (same contract as _read_sequential_record / _unf_pread).
struct list_stream {
    FILE* fp = nullptr;
    int fd = -1;
    int64_t* pos = nullptr;
    char* buf = nullptr;
    size_t buf_cap = 0;
    int64_t* buf_base = nullptr;
    int* buf_pos = nullptr;
    int* buf_len = nullptr;
    int* push = nullptr;
    bool* eof_flag = nullptr;
    bool* err_flag = nullptr;

    explicit list_stream(FILE* f) : fp(f) {}
    list_stream(int fdesc, int64_t& p, char* b, size_t cap,
                int64_t& bb, int& bp, int& bl, int& pb,
                bool& ef, bool& errf)
        : fd(fdesc), pos(&p), buf(b), buf_cap(cap),
          buf_base(&bb), buf_pos(&bp), buf_len(&bl),
          push(&pb), eof_flag(&ef), err_flag(&errf) {}

    int get() {
        if (fd < 0) return std::getc(fp);
#ifndef _WIN32
        if (*push >= 0) {
            int c = *push;
            *push = -1;
            ++(*pos);
            return c;
        }
        if (*buf_pos >= *buf_len) {
            ssize_t r;
            do {
                r = pread(fd, buf, buf_cap, *pos);
            } while (r < 0 && errno == EINTR);
            if (r < 0) {
                *err_flag = true;
                return EOF;
            }
            if (r == 0) {
                *eof_flag = true;
                *buf_base = *pos;
                *buf_pos = 0;
                *buf_len = 0;
                return EOF;
            }
            *buf_base = *pos;
            *buf_pos = 0;
            *buf_len = static_cast<int>(r);
        }
        unsigned char c = static_cast<unsigned char>(buf[(*buf_pos)++]);
        ++(*pos);
        return static_cast<int>(c);
#else
        return EOF;
#endif
    }

    void unget(int c) {
        if (c == EOF) return;
        if (fd < 0) {
            std::ungetc(c, fp);
            return;
        }
        *push = static_cast<unsigned char>(c);
        --(*pos);
        *eof_flag = false;
    }

    int64_t tell() const {
        if (fd < 0) return static_cast<int64_t>(ftell(fp));
        return *pos;
    }

    void seek(int64_t p) {
        if (p < 0) return;
        if (fd < 0) {
            fseek(fp, static_cast<long>(p), SEEK_SET);
            return;
        }
        *push = -1;
        *eof_flag = false;
        *pos = p;
        if (*buf_len > 0 && p >= *buf_base && p <= *buf_base + *buf_len) {
            *buf_pos = static_cast<int>(p - *buf_base);
        } else {
            *buf_base = p;
            *buf_pos = 0;
            *buf_len = 0;
        }
    }

    bool eof() const { return fd < 0 ? (feof(fp) != 0) : *eof_flag; }
    bool err() const { return fd < 0 ? (ferror(fp) != 0) : *err_flag; }
    void clear_err() {
        if (fd < 0) clearerr(fp);
        else { *eof_flag = false; *err_flag = false; }
    }
};

// Consume the trailing value separator of a completed list-directed token
// (F2018 13.10.2): optional horizontal blanks followed by an optional comma
// (or semicolon under DECIMAL='COMMA').  Any other character (including '\n',
// '/', or the start of the next value) is put back so ~read_builder() keeps
// record boundaries intact and the next token sees it.
inline void consume_list_value_separator(list_stream& ls, int next_c) {
    int c = next_c;
    while (c == ' ' || c == '\t' || c == '\r') c = ls.get();
    if ((c == ',' && !list_decimal_comma())
            || (c == ';' && list_decimal_comma())) {
        return;                        // consumed: this value's terminator
    }
    if (c != EOF) ls.unget(c);
}

inline bool read_list_token(list_stream& ls, char* tok, size_t cap) {
    int c;
    do {
        c = ls.get();
        if (c == EOF) return false;
    } while (c == ' ' || c == '\t' || c == '\n' || c == '\r');
    // A COMMA is a value SEPARATOR, not part of the token (F2018 13.10.2: a
    // value list is delimited by commas, blanks, or the record end).  Kept
    // inside the token it made the whole line "10,20,30,40" one
    // unparseable token, so every item of a comma-separated list-directed
    // read failed.  A comma in the VALUE position is a NULL value — an empty
    // slot that leaves its item unchanged — so it answers an EMPTY token
    // (n == 0) rather than "no value"; the caller distinguishes the two.
    // A separator in the value position is a NULL value (an empty slot that
    // leaves its item unchanged).  Which of the two it is depends on
    // DECIMAL= (see list_decimal_comma).
    if ((c == ',' && !list_decimal_comma()) || (c == ';' && list_decimal_comma())) {
        tok[0] = '\0';
        return true;
    }
    // A SLASH in the value position terminates the list-directed input list
    // (F2018 13.10.3.2); everything remaining on the record is ignored.
    if (c == '/') {
        while ((c = ls.get()) != EOF && c != '\n') {}
        if (c == '\n') ls.unget(c);
        tok[0] = '/';
        tok[1] = '\0';
        return true;
    }
    // An EXCLAMATION MARK in the value position starts a comment that runs
    // to the end of the record (F2018 13.10.2 / the `!` extension), so the
    // record carries no further value: answer an EMPTY token (a null value,
    // which leaves its item unchanged) and leave the stream at the record
    // end.  The NEXT item's call crosses the newline, so the value list
    // continues on the following record — but nothing is read from that
    // record here, which a look-ahead (the complex reader) must not do.
    if (c == '!') {
        while ((c = ls.get()) != EOF && c != '\n') {}
        if (c == '\n') ls.unget(c);
        tok[0] = '\0';
        return true;
    }
    size_t n = 0;
    if (n + 1 < cap) tok[n++] = (char)c;
    // A QUOTED value is ONE token, delimiters included: blanks, commas and
    // `!` inside the quotes are DATA (F2018 13.10.3.2), and a doubled quote
    // is an escaped one.  Without this the tokenizer split `'  !klmnopq!'`
    // at the blank and treated the `!` as a comment (measured: the second
    // character value came back as `"'"`).
    if (c == '\'' || c == '"') {
        const char q = (char)c;
        while ((c = ls.get()) != EOF) {
            if (n + 1 < cap) tok[n++] = (char)c;
            if (c == q) {
                int c2 = ls.get();
                if (c2 == q) { if (n + 1 < cap) tok[n++] = (char)c2; continue; }
                // Consume the value separator (optional blanks + `,`/`;`)
                // following the closing quote, just as unquoted values do
                // (F2018 13.10.2).  Leaving a trailing comma in the stream
                // caused the next call to read it as a NULL value.
                consume_list_value_separator(ls, c2);
                break;
            }
        }
        tok[n] = '\0';
        return true;
    }
    while ((c = ls.get()) != EOF) {
        if (c == ' ' || c == '\t' || c == '\n' || c == '\r') {
            // Blanks around a value are not part of it, and a COMMA after
            // them terminates THIS value rather than introducing the next
            // one (F2018 13.10.3.2: blanks preceding or following a value
            // are not part of it).  Leaving that comma in the stream made
            // the next item read it as a NULL, so `2.0 , 3.0` produced
            // 2.0, null, 3.0 (measured: gap_dg_list_read_4).
            //
            // With no comma the first non-blank is given back, exactly as
            // `fscanf` does: the record-boundary fixup in ~read_builder()
            // probes (and may rewind one character) from wherever the read
            // ended, so consuming a non-separator here shifts every
            // following read by one byte — enough to change which token the
            // next read sees.  (LAPACK's `sec` driver spun on that shift.)
            consume_list_value_separator(ls, c);
            break;
        }
        // The separator itself is consumed, not data.
        if ((c == ',' && !list_decimal_comma())
                || (c == ';' && list_decimal_comma())) break;
        // A `/` directly attached to an unquoted value (e.g. `20 9437/` in
        // NJOY2016) terminates THIS value and stays in the stream so the
        // next item (or ~read_builder) observes the list-directed terminator
        // (F2018 13.10.3.2).
        if (c == '/') {
            ls.unget(c);
            break;
        }
        if (c == '!') {
            // A `!` ATTACHED to a token makes that token malformed (it is
            // not a separator here): measured `"10  1!2"` gives 5010 with
            // BOTH items unchanged.  Keeping it inside the token is what
            // makes the numeric parse reject it, which is the point.
            if (n + 1 < cap) tok[n++] = (char)c;
            while ((c = ls.get()) != EOF && c != '\n') {}
            if (c == '\n') ls.unget(c);
            break;
        }
        if (n + 1 < cap) tok[n++] = (char)c;
    }
    tok[n] = '\0';
    return n > 0;
}

inline bool read_list_token(FILE* fp, char* tok, size_t cap) {
    list_stream ls(fp);
    return read_list_token(ls, tok, cap);
}

// The value of one list-directed item: the pending repeat's cached text when
// one is outstanding, otherwise the next token.  Returns false when there is
// no value at all (end of input); *is_null* marks a null item, which leaves
// its target unchanged.
inline bool next_list_value(list_stream& ls, list_repeat& rep, char* tok,
                            size_t cap, bool& is_null) {
    if (rep.ended) { is_null = true; tok[0] = '\0'; return true; }
    if (rep.remaining > 0) {
        --rep.remaining;
        is_null = rep.is_null;
        if (rep.is_null) { tok[0] = '\0'; return true; }
        std::snprintf(tok, cap, "%s", rep.value.c_str());
        return true;
    }
    if (!read_list_token(ls, tok, cap)) return false;
    // A ``/`` TERMINATES the value list (F2018 13.10.3.2): it is not a
    // value, and every item still owing takes no value.  Reading it as a
    // value consumed one item and let the next item run into the FOLLOWING
    // record (measured: gap_dg_read_repeat's " 2*1  3*2 /" fed 12 to the
    // last element instead of leaving it alone).
    {
        const char* q = tok;
        while (*q == ' ' || *q == '\t') ++q;
        if (*q == '/') { rep.ended = true; is_null = true; return true; }
    }
    // An EMPTY token is a NULL value — the `c,,c` spelling (a separator with
    // nothing between, F2018 13.10.3.2) or a comment.  It leaves its item
    // UNCHANGED, which is a successful read of "no value", not an error.
    if (tok[0] == '\0') { is_null = true; return true; }
    long count = 1;
    std::string value;
    if (split_list_repeat(tok, count, value, is_null)) {
        if (count > 1) {
            rep.remaining = count - 1;
            rep.is_null = is_null;
            rep.value = value;
        }
        std::snprintf(tok, cap, "%s", value.c_str());
    }
    return true;
}

inline bool next_list_value(FILE* fp, list_repeat& rep, char* tok,
                            size_t cap, bool& is_null) {
    list_stream ls(fp);
    return next_list_value(ls, rep, tok, cap, is_null);
}

// DECIMAL='COMMA' makes the comma the DECIMAL POINT of a numeric value
// ("3,5" is 3.5) instead of a value separator.  Normalize the token for the
// C parsers, which only know '.'.  A token carrying BOTH separators has two
// decimal points and is not a number.
inline bool normalize_decimal_point(char* tok) {
    if (!list_decimal_comma()) return true;
    bool seen = false;
    for (char* q = tok; *q; ++q) {
        if (*q == ',') {
            if (seen) return false;
            seen = true;
            *q = '.';
        } else if (*q == '.') {
            return false;   // '.' is not part of a value under DECIMAL='comma'
        }
    }
    return true;
}

// Parse the token already in *tok* (see read_list_token) as a Fortran
// numeric value.  Returns true when the token is a complete number.
inline bool parse_fortran_number(const char* tok, double& value) {
    char norm[512];
    const char* end = fortran_number_to_c(tok, norm, sizeof(norm));
    if (end == nullptr) return false;
    for (const char* p = end; *p; ++p)
        if (*p != ' ' && *p != '\t') return false;   // trailing junk
    char* stop = nullptr;
    value = std::strtod(norm, &stop);
    return stop != norm && *stop == '\0';
}

// Read ONE complex value for list-directed input: F2018 12.11.5 / 13.10.3.2,
// a complex datum is a real part, a COMMA, and an imaginary part, any of
// which may be delimited by parentheses.
//
//   `( 1.0, 2.0)`   `(1.0,2.0)`   `1.0,2.0`   `( 1.0 , 2.0 )`
//
// All four are one complex value and must consume the same input — that is
// the whole point.  How many RECORDS a list-directed read advances by is
// decided by how many VALUES it takes, not by how many whitespace-separated
// tokens it happens to chew through: `TESTING/EIG/ced.in` puts one complex
// value on each record, written as three tokens `( `, `0.0,` and `0.0)`.
// Consuming one token per value left the stream ~2/3 of a record short per
// value, so every later record was misaligned.
//
// Token-driven state machine, so the whitespace is never significant:
//   1. take a token, skip any leading '(',
//   2. parse the real part,
//   3. if the token held a ',' (or we are inside parentheses) take the next
//      token and parse the imaginary part,
//   4. consume a closing ')' that stands alone in its own token.
//
// Returns 1 when a value was read, 0 when nothing was available (the stream
// is left where it was), and -1 when a token arrived but was malformed (the
// token was consumed, so the caller must not retry it).
// Classify one token of a complex value: strip punctuation, remember which
// punctuation was seen, and parse whatever number is left (if any).
struct _cx_tok {
    bool paren = false, comma = false, closed = false, empty = true;
    bool number = false;
    double value = 0.0;
    // A single whitespace-delimited token can carry BOTH parts —
    // `(-6.0,-6.0)` is one token, not three.  The text after the comma is
    // parsed into `second` here rather than discarded: discarding it made
    // the caller reach for the NEXT token for the imaginary part, which by
    // then belongs to the following value (or the following record).
    bool second = false;
    double second_value = 0.0;
    // `t.comma` alone cannot say whether the imaginary part is still to
    // come: it is true BOTH for `,2.0)` (comma before the number, so the
    // value is complete) and for `(3.0,` (comma after the number, so the
    // imaginary part is in the NEXT token).  The two need opposite handling.
    // This flag is the "after" case: the number was already scanned when the
    // comma was met.
    bool comma_after_number = false;
};

inline bool _cx_take(list_stream& ls, _cx_tok& t, list_repeat& rep) {
    char tok[512];
    t = _cx_tok();
    // ``r*c`` repeats a COMPLEX value too (F2018 13.10.3.2 applies to every
    // list item): the count is split off before the punctuation scan, so
    // ``4*(1.0,2.0)`` feeds the same value four times.  Leaking the '4*'
    // into the real part made the value malformed.
    if (rep.remaining > 0) {
        --rep.remaining;
        if (rep.is_null) { t.empty = true; return true; }
        std::snprintf(tok, sizeof(tok), "%s", rep.value.c_str());
    } else {
        if (!read_list_token(ls, tok, sizeof(tok))) return false;
        if (std::strchr(tok, '!') == nullptr) {
            long count = 1;
            std::string value;
            bool is_null = false;
            if (split_list_repeat(tok, count, value, is_null)) {
                // A complex value may span a COMMA, and the tokenizer ends a
                // token there, so ``4*(1.0,2.0)`` arrives as ``4*(1.0``.
                // The repeat's value is therefore COMPLETED here: when the
                // text so far opened a '(' it does not close, the following
                // characters up to the closing ')' belong to the value.
                int depth = 0;
                for (char ch : value) {
                    if (ch == '(') ++depth;
                    else if (ch == ')') --depth;
                }
                if (depth > 0) {
                    char more[512];
                    size_t m = 0;
                    int ch;
                    while (m + 1 < sizeof(more)) {
                        ch = ls.get();
                        if (ch == EOF) break;
                        if (ch == '\n' || ch == ' ' || ch == '\t') {
                            ls.unget(ch);
                            break;
                        }
                        more[m++] = (char)ch;
                        if (ch == ')') break;
                    }
                    more[m] = '\0';
                    // The separator that ended the token WAS a comma, and
                    // the tokenizer consumes it — it is part of this value,
                    // not a value separator.
                    if (m > 0) value += ',';
                    value += more;
                }
                if (count > 1) {
                    rep.remaining = count - 1;
                    rep.is_null = is_null;
                    rep.value = value;
                }
                if (is_null) { t.empty = true; return true; }
                std::snprintf(tok, sizeof(tok), "%s", value.c_str());
            }
        }
    }
    // An EXCLAMATION MARK attached to the token is not a comment (F2018
    // 13.10.2: a comment starts at a blank or at the record start), so the
    // value is malformed — the same rule the plain-token path enforces by
    // keeping the '!' inside the token.  Here the '!' sits AFTER the
    // closing ')' the punctuation scan below stops at, so it would
    // otherwise be dropped: measured `(51.25,87.75)!` read as a clean
    // complex value where gfortran reports 5010.
    if (std::strchr(tok, '!') != nullptr) {
        t.empty = false;
        t.number = false;
        return true;                    // consumed junk
    }
    char* p = tok;
    for (; *p; ++p) {
        if (*p == '(') { t.paren = true; continue; }
        if (*p == ',') { t.comma = true; continue; }
        if (*p == ')') { t.closed = true; continue; }
        break;                                   // start of the number
    }
    // Split at the first ',' — before it is the real part, after it (if
    // anything) is the imaginary part, both inside this one token.
    char* after_comma = nullptr;
    for (char* q = p; *q; ) {
        // A NaN/Infinity spelling carries its OWN parentheses — `NAN(0x111)`
        // — and those are part of the NUMBER, not delimiters of the complex
        // value.  Skipping the matched spelling whole is what keeps
        // `(NAN(0x111),0.0)` one value whose real part is a NaN; reading the
        // payload's ')' as the complex value's own terminator truncated the
        // real part to `NAN(0x111` and failed the read (gap_dg_nan_6).
        if (const char* ni = _nan_or_inf_end(q)) {
            q = const_cast<char*>(ni);
            continue;
        }
        if (*q == ')' ) { t.closed = true; *q = '\0'; break; }
        if (*q == ',') {
            t.comma = true;
            // `p` is where the number starts.  A non-empty run before the
            // comma means the comma came AFTER the real part (`(3.0,`), so
            // the imaginary part is still in the next token — the caller
            // must take one more.  An empty run means the comma came FIRST
            // (`,2.0)`), which happens when the input spells the value with
            // a blank before the comma: `(3.0 ,4.0)`.  That splits into
            // `(3.0` + `,4.0)`, and the second token already carries BOTH
            // parts, so taking a further token swallows the next value.
            t.comma_after_number = (q != p);
            *q = '\0';
            after_comma = q + 1;
            break;
        }
        ++q;
    }
    if (after_comma != nullptr) {
        // Same NaN/Infinity skip as above: `(0.0,-NaN(123))` puts a ')' in
        // the IMAGINARY part's spelling, and reading it as the complex
        // value's terminator truncated that part to `-NaN(123`.
        for (char* q = after_comma; *q; ) {
            if (const char* ni = _nan_or_inf_end(q)) {
                q = const_cast<char*>(ni);
                continue;
            }
            if (*q == ')') { t.closed = true; *q = '\0'; break; }
            ++q;
        }
        char* s = after_comma;
        while (*s == ' ' || *s == '\t') ++s;
        if (*s != '\0' && parse_fortran_number(s, t.second_value))
            t.second = true;
    }
    for (char* q = p; *q; ++q)
        if (*q != ' ' && *q != '\t') { t.empty = false; break; }
    if (!t.empty) {
        if (!parse_fortran_number(p, t.value)) return true;   // malformed, but consumed
        t.number = true;
    }
    return true;
}

inline bool _cx_take(FILE* fp, _cx_tok& t, list_repeat& rep) {
    list_stream ls(fp);
    return _cx_take(ls, t, rep);
}

inline int read_complex_pair(list_stream& ls, double& re, double& im,
                             list_repeat& rep) {
    re = 0.0; im = 0.0;
    _cx_tok t;
    if (!_cx_take(ls, t, rep)) return 0;         // nothing there at all
    if (t.empty) {
        // A bare `(` (or `,`) — the value continues in the next token.
        if (!_cx_take(ls, t, rep)) return -1;
    }
    if (!t.number) return -1;                    // consumed junk
    re = t.value;

    // Both parts in ONE token: `(-6.0,-6.0)`.  Take the imaginary part from
    // this same token.  Falling through to the comma branches below would
    // read the NEXT token, which is the following value — measured on
    // ced.in's CSX section, where that turned `(-6,-6) (-7,-7)` into
    // `(-6,-7)` and misaligned every later record.
    //
    // This must be checked BEFORE the `t.closed` early-out below: the dense
    // form's trailing `)` sits in the same token, so `closed` is set too and
    // the early-out would return with the imaginary part still zero.
    if (t.second) {
        im = t.second_value;
        if (t.closed) return 1;
        int64_t pos2 = ls.tell();
        _cx_tok c2;
        if (_cx_take(ls, c2, rep) && !c2.closed) {
            if (pos2 >= 0) ls.seek(pos2);
        }
        return 1;
    }

    if (t.closed) return 1;                      // `1.5)` — imaginary part omitted

    if (!t.comma) {
        // `( 1.5` — the comma (and the imaginary part) is in the next token.
        if (!_cx_take(ls, t, rep)) return -1;
        if (t.empty) {
            if (!_cx_take(ls, t, rep)) return -1;
        }
        if (t.comma && !t.comma_after_number) {
            // `(3.0 ,4.0)` — the input used a blank before the comma, so the
            // value split as `(3.0` + `,4.0)`.  The real part came from the
            // first token and the imaginary part is THIS token's number, so
            // the value is COMPLETE.  Taking one more token here swallowed
            // the following value: measured on zbal.in:326, where every such
            // spelling lost a value and the read drifted to EOF by the 13th
            // example (zbal/zbal_64 died with gfortran's `End of file`).
            //
            // `comma_after_number` is what separates this from `(3.0,` +
            // `4.0)`, where the comma ends the real part and the imaginary
            // part really is in the next token — that form must still take
            // one more.  Both have `t.comma` set; only the position of the
            // comma relative to the number tells them apart.
            im = t.value;
            if (t.closed) return 1;
            int64_t pos = ls.tell();
            _cx_tok c;
            if (_cx_take(ls, c, rep) && !c.closed) {
                if (pos >= 0) ls.seek(pos);
            }
            return 1;
        }
        if (t.comma) {
            if (!_cx_take(ls, t, rep)) return -1;
        }
    } else {
        if (!_cx_take(ls, t, rep)) return -1;
    }
    if (t.empty || !t.number) return -1;
    im = t.value;
    if (t.closed) return 1;

    // `( 1.5 , 2.5 )` — the ')' stands alone in a further token.
    int64_t pos = ls.tell();
    _cx_tok c;
    if (_cx_take(ls, c, rep) && !c.closed) {
        if (pos >= 0) ls.seek(pos);
    }
    return 1;
}

inline int read_complex_pair(FILE* fp, double& re, double& im,
                             list_repeat& rep) {
    list_stream ls(fp);
    return read_complex_pair(ls, re, im, rep);
}

// ═══════════════════════════════════════════════════════════════
// READ builder — chainable like write_builder
//
//   Fortran:  READ(10, '(I5)') num
//   C++:      f2c::read(10, "(I5)"), num;
//
//   Fortran:  READ(10, '(I5)', END=99) num
//   C++:      f2c::read(10, "(I5)").end(99), num;
//
//   Fortran:  READ(10, *) a, b
//   C++:      f2c::read_stmt(10), a, b;
// ═══════════════════════════════════════════════════════════════
struct read_builder {
    FILE* fp;
    UnitInfo* _info = nullptr;  // non-null only for non-adopted, open units
    bool owns_fp = false;
    const char* fmt = nullptr;           // nullptr → list-directed
    std::string _owned_fmt;
    bool _fmt_owned = false;
    bool is_unformatted = false;
    int end_label = 0;
    int err_label = 0;
    iostat_var iostat_ptr;
    bool read_error = false;             // set when fscanf fails (triggers err=)
    // A DT edit descriptor met an item that cannot be transferred by defined
    // I/O (F2018 13.7.6 + 12.6.4.8): the statement's own error condition,
    // reported with the processor's message rather than as a generic read
    // failure.  Distinguished from read_error because the CODE differs
    // (gfortran 5006 for this, 5005 for a field/format mismatch).
    bool dtio_error = false;
    bool end_of_file = false;            // set when fp is null (triggers end=)
    // Direct-access record read failure kind.  A direct READ that cannot
    // satisfy the requested data is an I/O error (ERR= branch) with a
    // compiler-specific positive IOSTAT — NOT an end-of-file condition,
    // which is what feof() alone would suggest after a failed direct read.
    //   DIRECT_READ_OOB:   requested record lies beyond EOF
    //                      (gfortran 5002 / ifort 36)
    //   DIRECT_READ_SHORT: record exists but is shorter than the requested
    //                      data (gfortran 5016 / ifort 36)
    enum direct_read_err : int { DIRECT_READ_OK = 0, DIRECT_READ_OOB = 1, DIRECT_READ_SHORT = 2 };
    direct_read_err direct_record_error = DIRECT_READ_OK;
    int rec_num = 0;                     // direct access record number (0 = sequential)
    int unit_num = 0;                    // Fortran unit number
    // The record has been seeked to: the FIRST item of the statement
    // positions the stream, later items continue from there.
    bool _direct_seek_done = false;
    // Internal-source mode (sscanf from an in-memory CHARACTER buffer):
    // when _src != nullptr, formatted sequential reads come straight from
    // the buffer instead of a FILE*.  fp stays nullptr and every FILE*-based
    // path (direct/unformatted/adopted/list-directed-external) is bypassed.
    const char* _src = nullptr;
    size_t _src_len = 0;
    size_t _src_pos = 0;                 // consumed offset into _src
    // Set when *this* builder owns the source text (an ARRAY internal file,
    // whose records are its elements and therefore have to be materialized
    // into one buffer with record separators).  A move re-points _src at the
    // moved-to member: the pointer must never dangle into a moved-from or
    // destroyed std::string.
    std::string _owned_src;
    bool _src_owned = false;
    char* _fmem_buf = nullptr;
    // A pending ``r*c`` / ``r*`` repeat from the list-directed input
    // (F2018 13.10.3.2).  It lives on the READER rather than on one item's
    // parse because the count spans ITEMS: ``read(u,*) a, b`` over
    // ``2*4.0`` feeds 4.0 to each.  See ``next_list_value``.
    list_repeat _list_rep;
    // At least one item of THIS statement's list-directed read took a value
    // (a value, a null, or a complex pair).  The destructor needs it to tell
    // "the records ended and the file did too" — a SUCCESSFUL read whose
    // last record carries no newline, which is how an internal file always
    // looks — from "nothing could be read at all", which is end-of-file
    // (F2018 12.11).
    bool _list_item_ok = false;
    // 1-based ordinal of the list-directed item being read, for the IOMSG=
    // text a bad value produces.  libgfortran counts the same way
    // (list_formatted_read: item_count++ once per element, before the read),
    // and every one of its list-input messages names it:
    //   "Bad integer for item 3 in list input"
    //   "Bad real number in item 4 of list input"
    //   "Bad logical value while reading item 4"
    //   "Bad repeat count in item 3 of list input"
    //   "Bad complex floating point number for item 2"
    // (gap_dg_pr59700 asserts all five).
    int _list_item_no = 0;
    // DECIMAL= (F2018 R1215): 'POINT' (the default) or 'COMMA'.  It names the
    // character that separates a decimal fraction — and therefore the one
    // that CANNOT separate values: with DECIMAL='COMMA' a comma is part of
    // the number and the semicolon is the separator, and vice versa.  A
    // separator of the wrong kind is an input error (gfortran's IOSTAT 5010),
    // not a silently accepted value.
    int _decimal_comma = 0;      // 1 = DECIMAL='COMMA'
    // A STATEMENT specifier overrides the one the connection was opened with
    // (F2018 12.5.6.7: OPEN's DECIMAL= applies "unless a DECIMAL= specifier
    // is present in the data transfer statement"), so the connection's value
    // is consulted only when the statement names none.
    bool _decimal_stmt = false;

    // Apply a DECIMAL= specifier value.  One setter for both the statement
    // form (READ(..., DECIMAL=)) and the connection form (OPEN(DECIMAL=)).
    void _set_decimal(const char* v, bool from_statement = true) {
        if (!v) return;
        std::string s(v);
        for (auto& c : s) c = (char)toupper((unsigned char)c);
        while (!s.empty() && s.back() == ' ') s.pop_back();
        if (s.empty()) return;
        if (from_statement) _decimal_stmt = true;
        else if (_decimal_stmt) return;   // the statement's value wins
        _decimal_comma = (s == "COMMA") ? 1 : 0;
    }
    template<size_t N>
    void _set_decimal(const fstring<N>& v) {
        std::string s(v.data(), v.capacity());
        _set_decimal(s.c_str());
    }
    template<size_t N>
    void _set_decimal(const common_ref<fstring<N>>& v) {
        _set_decimal(static_cast<const fstring<N>&>(v));
    }
    void _set_decimal(const fstring_view& v) {
        if (!v.data()) return;
        std::string s(v.data(), v.capacity());
        _set_decimal(s.c_str());
    }
    enum list_input_err { LIE_INTEGER, LIE_REAL, LIE_LOGICAL, LIE_COMPLEX, LIE_REPEAT };
    void _list_bad(list_input_err kind) {
        const char* f = "";
        switch (kind) {
            case LIE_INTEGER: f = "Bad integer for item %d in list input"; break;
            case LIE_REAL:    f = "Bad real number in item %d of list input"; break;
            case LIE_LOGICAL: f = "Bad logical value while reading item %d"; break;
            case LIE_COMPLEX: f = "Bad complex floating point number for item %d"; break;
            case LIE_REPEAT:  f = "Bad repeat count in item %d of list input"; break;
        }
        char _m[96];
        std::snprintf(_m, sizeof(_m), f, _list_item_no);
        iomsg_ptr.assign(_m);
    }

    // ── Parsed formatted read state ──
    int item_index = 0;
    int n_specs = 0;
    // Spec lists are dynamic (std::vector): a format like (94A1) expands to
    // 94 individual specs — a fixed-size cap would silently truncate the
    // format and corrupt record-boundary tracking.
    std::vector<int> r_decimals;        // decimal places for each spec (for E/D/F scaling)
    std::vector<int> _spec_widths;      // field width for each spec
    std::vector<std::string> r_specs;   // individual scanf specifiers like "%3d"
    bool specs_parsed = false;
    std::vector<char> _spec_record_break; // true = read a new record before this spec
    std::vector<int> _spec_x_skip;        // X-editing width to skip before this spec
    std::vector<int> _spec_tab_col;       // Tn's absolute column (-1 = none)
    // Fortran format reversion point: when the format is exhausted mid-read,
    // processing resumes at the start of the innermost format group (not the
    // format start).  Populated by _parse_record_breaks().
    int _reversion_start = 0;

    // The spec index at which a DT edit descriptor edited an item that came
    // with no defined-I/O procedure (-1 = none).  A DT descriptor names the
    // item's OWN defined-I/O procedure (F2018 13.7.6), and a defined-I/O
    // transfer never reaches the runtime with a DT format — the lowering
    // emits a direct call to that procedure — so a DT descriptor here can
    // only be editing an item that has none: the error condition gfortran
    // reports as 5006 (see _dt_spec_error and ~read_builder).
    int _dt_spec = -1;

    // ── Format-cache alias (read analog of write_builder::_cached_fmt) ──
    // On a format-cache hit this points at the immutable cache entry and the
    // four read-only spec vectors below (r_decimals, _spec_widths, r_specs,
    // _spec_x_skip) stay EMPTY — the accessors return the cached node's
    // vectors instead.  Only _spec_record_break is copied per-builder because
    // consumption clears its flags at reversion (must not disturb the shared
    // entry).  Node-stable: the cache never erases, so the pointer stays
    // valid for the process lifetime once stored.
    const ParsedReadFmt* _cached_rfmt = nullptr;
    const std::vector<int>& _r_decimals() const {
        return _cached_rfmt ? _cached_rfmt->r_decimals : r_decimals;
    }
    const std::vector<int>& _r_widths() const {
        return _cached_rfmt ? _cached_rfmt->spec_widths : _spec_widths;
    }
    const std::vector<std::string>& _r_specs() const {
        return _cached_rfmt ? _cached_rfmt->r_specs : r_specs;
    }
    const std::vector<int>& _r_xskip() const {
        return _cached_rfmt ? _cached_rfmt->spec_x_skip : _spec_x_skip;
    }
    const std::vector<int>& _r_tabcol() const {
        return _cached_rfmt ? _cached_rfmt->spec_tab_col : _spec_tab_col;
    }

    // ── Non-advancing completion (F2018 12.6.4.5) ──
    // Publishes the resumed-or-consumed record state, sets SIZE=, and
    // reports the end-of-record condition through the statement's own
    // ERR=/EOR= class.  Called from the destructor so it runs once, after
    // every item of the statement has been transferred.
    void _finish_nonadv() {
        // unit_num == 0 marks an internal-file reader (ADVANCE='NO' is only
        // for external units; F2018 C1221). Negative values are valid Fortran
        // NEWUNIT= handles (F2018 12.5.6.12), except while a defined-I/O
        // internal-file frame owns the same number (gfortran -10).
        if (!_adv_no || unit_num == 0 || is_active_internal_unit(unit_num)) return;
        if (_nonadv_done) return;
        _nonadv_done = true;
        // A DT item's error condition is already the statement's answer; the
        // record bookkeeping below must not turn it into an end-of-record.
        // SIZE= still reports what the statement transferred, i.e. nothing
        // (measured: gfortran answers SIZE=0 alongside the 5006).
        if (dtio_error) { size_out.assign(0); return; }
        // SIZE= counts the characters the statement actually TRANSFERRED,
        // i.e. those the record holds — not the WIDTH the format asked for
        // (a field running past the record end is padded, not transferred).
        long here = (long)_record_offset;
        if (here > (long)_record_len) here = (long)_record_len;
        long consumed = here - (long)_nonadv_base;
        if (consumed < 0) consumed = 0;
        size_out.assign(consumed);
        // The record ran out while items were still owed: Fortran's
        // end-of-record condition (F2018 12.11).  gfortran's code is -2, the
        // same value ISO_FORTRAN_ENV names IOSTAT_EOR.  A statement that
        // consumed exactly what it asked for met no such condition, even
        // when it reached the record end.
        _eor_cond = (_eor_cond
                     || (_record_len > 0
                         && (size_t)_record_offset > (size_t)_record_len));
        if (_eor_cond) {
            iostat_ptr.assign(iostat_eor);
            // The end-of-record condition is NOT an error: `ok()` must stay
            // true so ERR= does not also transfer control.
            read_error = false;
        }
        try {
            if (units().is_connected(unit_num)) {
                auto& _na = units().get_info(unit_num);
                if (_eor_cond || _record_len <= 0) {
                    _na.clear_nonadv_read_state();
                } else {
                    _na.set_nonadv_read_state(_record_buf, _record_len, _record_offset);
                }
            }
        } catch (...) {}
    }

    // ── Record-based read state ──
    char _record_buf[1024];
    int _record_offset = 0;
    int _record_len = 0;               // actual bytes in _record_buf (trailing newline excluded)
    // Did the LAST sequential record read consume its terminating '\n'?
    // True when the read stopped at a newline (position already past the
    // record boundary); false when it stopped mid-record (record longer
    // than _record_buf, or EOF-terminated).  The destructor's record-
    // boundary look-ahead may only run in the false case — see ~read_builder().
    bool _record_ended_with_nl = false;

    // Did this statement already advance past one whole record itself?
    // Only ``_consume_record`` — the emitter's spelling of a READ with an
    // EMPTY input list — does that, and it does it *before* the destructor
    // runs.  A data transfer statement with no input items still positions
    // the file after the current record (F2018 12.6.4: the statement is a
    // data transfer whatever its item list holds), and the destructor's
    // formatted / list-directed fixup below performs exactly that advance.
    // Both running means TWO records are discarded per statement, so a
    // driver looping until ``IOSTAT /= 0`` over three records stopped after
    // the first two and reported the count of a read that never happened
    // (measured: gap_dg_list_read_8's ``i /= 4``).  The flag makes the two
    // mutually exclusive: whoever advanced the stream says so here, and the
    // other leaves it alone.
    bool _record_consumed = false;

    // ── BN/BZ blank mode and P-scale factor ──
    int _blank_mode = 0;             // 0=default, 1=BN (blanks nullified), 2=BZ (blanks as zeros)
    int _scale_factor = 0;           // P-scale factor (e.g., 1 for 1P, -1 for -1P)

    // ── Unformatted record tracking ──
    int32_t _unformatted_rec_data_size = -1;  // data size from header marker
    long _unformatted_rec_start_pos = -1;     // file offset right after header marker
    long _unf_bytes_read = 0;                 // data bytes consumed in current seq record
    bool _unformatted_rec_marker_read = false; // have we read the header marker?
    // Cached result of _fmt_has_dt(): -1 = unknown, 0 = no DT, 1 = has DT.
    mutable int8_t _fmt_dt_cached = -1;
    // The statement's input list asked for MORE bytes than the current
    // sequential record holds (F2018 12.6.4.2): an I/O error, reported as
    // gfortran's 5016 / "I/O past end of record on unformatted file".  The
    // short transfer itself is kept — the items the record did satisfy hold
    // their values.
    bool _unf_short_record = false;
    // The record's own header marker promised more data than the file
    // contains: the file's unformatted structure is broken (gfortran 5017),
    // which is NOT an end-of-file condition even though the physical read
    // runs into EOF.
    bool _unf_corrupt = false;
    // This statement already advanced past one unformatted record — see
    // ``_consume_record``'s unformatted branch.  The record-boundary fixup
    // in ``_finish_body`` runs for every statement on an unformatted
    // sequential connection and would otherwise skip a SECOND record.
    bool _unf_record_advanced = false;
    // Non-advancing READ state (F2018 12.6.4.5).  ``_advance`` is the
    // statement's ADVANCE= spelling; ``eor_label`` is its EOR= target and
    // ``size_out`` the SIZE= sink.  ``_nonadv_active`` (per builder) means
    // this statement RESUMED inside an existing record instead of loading a
    // new one.
    bool _adv_no = false;
    int eor_label = 0;
    f2c::detail::int_sink size_out;
    bool _nonadv_active = false;
    // The two completion passes each run once.  A query (ok()/was_eof()/
    // eor()) publishes the non-advancing results FIRST, so a statement that
    // branches on them after the read sees the final values rather than the
    // ones from before the transfer.
    bool _nonadv_done = false;
    bool _finished = false;
    size_t _nonadv_base = 0;   // _record_offset when this statement started
    // Set when the statement met the END OF ITS RECORD while more items
    // were still owed — the end-of-record condition EOR= catches.
    bool _eor_cond = false;
    // The statement was refused before any transfer (invalid REC=, unit out
    // of range); the destructor reports its code and message.
    bool _rejected = false;
    int _reject_code = 0;
    const char* _reject_msg = nullptr;
    iomsg_var iomsg_ptr;

    // Adopted Fortran-runtime stream: pread at this tracked offset so the
    // shared kernel file offset stays exactly where the Fortran runtime
    // left it (same contract as the formatted _read_sequential_record
    // path — see unit_manager._sync_fortran_unit).  -1 = not adopted,
    // use plain stdio reads.  Seeded from units().adopted_read_offset()
    // (= the Fortran logical position after the FLUSH resync) and written
    // back by ~read_builder() after the record-boundary fixup.
    int64_t _pread_base = -1;
    // Buffered pread cursor state for list-directed reads on adopted units
    // (reuses _record_buf, which list-directed reads leave unused).
    int64_t _list_buf_base = 0;
    int _list_buf_pos = 0;
    int _list_buf_len = 0;
    int _list_push = -1;
    bool _list_eof = false;
    bool _list_err = false;

    bool _list_pread_active() const {
        return unit_num != 0 && !fmt && !is_unformatted && rec_num == 0
               && _pread_base >= 0 && fp;
    }

    list_stream _make_list_stream() {
        if (_list_pread_active()) {
            return list_stream(fileno(fp), _pread_base,
                               _record_buf, sizeof(_record_buf),
                               _list_buf_base, _list_buf_pos, _list_buf_len,
                               _list_push, _list_eof, _list_err);
        }
        return list_stream(fp);
    }

    UnitInfo* _unit_info() const {
        if (__builtin_expect(_info != nullptr, 1)) return _info;
        return (unit_num != 0) ? units().find_info(unit_num) : nullptr;
    }

    bool _is_stream() const {
        if (unit_num <= 0) return false;
        UnitInfo* inf = _unit_info();
        return inf && inf->is_stream;
    }

    // ── Formatted constructor ──
    read_builder(FILE* f, const char* fm, int u = 0, UnitInfo* inf = nullptr)
        : fp(f), _info(inf), fmt(fm), unit_num(u) {
        _record_buf[0] = '\0'; _record_offset = 0; _record_len = 0;
        _blank_mode = 0; _scale_factor = 0;
        if (!inf) { _mark_transfer(); _init_pread_base(); }
    }
    read_builder(FILE* f, std::string&& fm, int u = 0, UnitInfo* inf = nullptr)
        : fp(f), _info(inf), fmt(nullptr), _owned_fmt(std::move(fm)), _fmt_owned(true),
          unit_num(u) {
        fmt = _owned_fmt.c_str();
        _record_buf[0] = '\0'; _record_offset = 0; _record_len = 0;
        _blank_mode = 0; _scale_factor = 0;
        if (!inf) { _mark_transfer(); _init_pread_base(); }
    }

    // ── List-directed constructor ──
    explicit read_builder(FILE* f, int u = 0, UnitInfo* inf = nullptr)
        : fp(f), _info(inf), unit_num(u) {
        _record_buf[0] = '\0'; _record_len = 0;
        if (inf) inf->invalidate_fmt_read_cache();
        else { _mark_transfer(); _init_pread_base(); }
    }

    // A READ is a data transfer: it ends the "just rewound, still at BOF"
    // state that INQUIRE(POS=) reports as character 1 (round-26 audit O3).
    // Constructing the builder IS the transfer — the conversion emits
    // `f2c::read(u,fmt), vars...`, and a READ on an unopened unit still
    // counts as the failed attempt gfortran sees.
    void _mark_transfer() {
        if (unit_num != 0) units().clear_rewind_pos(unit_num);
    }

    // ── Internal-source formatted constructor ──
    // Formatted READ from an in-memory CHARACTER buffer (the ``sscanf``
    // helpers).  Reads the source directly into _record_buf without a
    // FILE* — no fmemopen/fclose/fgetc per statement.  Only valid for
    // sequential formatted reads (rec_num==0, no adoption, no unformatted);
    // any caller needing those paths must use the FILE* constructors.
    read_builder(const char* src, size_t len, const char* fm)
        : fp(nullptr), fmt(fm), unit_num(0), _src(src), _src_len(len) {
        _record_buf[0] = '\0'; _record_offset = 0; _record_len = 0;
        _blank_mode = 0; _scale_factor = 0;
    }
    read_builder(const char* src, size_t len, std::string&& fm)
        : fp(nullptr), fmt(nullptr), _owned_fmt(std::move(fm)), _fmt_owned(true),
          unit_num(0), _src(src), _src_len(len) {
        fmt = _owned_fmt.c_str();
        _record_buf[0] = '\0'; _record_offset = 0; _record_len = 0;
        _blank_mode = 0; _scale_factor = 0;
    }

    // Owning form: an ARRAY internal file's records (its elements) joined
    // into one buffer, one record per line.  Taking the string by value and
    // keeping it ALIVE for the builder's lifetime is what makes the _src
    // pointer safe: the reads happen in this object's destructor, after the
    // caller's full-expression temporaries would already be gone.
    read_builder(std::string&& src, const char* fm)
        : fp(nullptr), fmt(fm), unit_num(0), _owned_src(std::move(src)),
          _src_owned(true) {
        if (!fm) {
            // LIST-DIRECTED has no format to walk, so the item reader is the
            // token scanner, which reads from a STREAM — and `_src` is a
            // buffer.  Falling into the `_src` mode left `fp` null and the
            // scanner dereferenced it (measured: gap_dg_arrayio_10's
            // `read(arraydata,*) tmp` SIGSEGV).  Allocate a heap buffer for
            // fmemopen so moving read_builder never invalidates an SSO buffer.
            size_t n = _owned_src.size();
            _fmem_buf = new char[n > 0 ? n : 1];
            if (n > 0) std::memcpy(_fmem_buf, _owned_src.data(), n);
            else _fmem_buf[0] = '\0';
            fp = fmemopen(_fmem_buf, n, "r");
            owns_fp = fp != nullptr;
            return;
        }
        _src = _owned_src.data();
        _src_len = _owned_src.size();
        _record_buf[0] = '\0'; _record_offset = 0; _record_len = 0;
        _blank_mode = 0; _scale_factor = 0;
    }
    read_builder(std::string&& src, std::string&& fm)
        : fp(nullptr), fmt(nullptr), _owned_fmt(std::move(fm)), _fmt_owned(true),
          unit_num(0), _owned_src(std::move(src)), _src_owned(true) {
        fmt = _owned_fmt.c_str();
        _src = _owned_src.data();
        _src_len = _owned_src.size();
        _record_buf[0] = '\0'; _record_offset = 0; _record_len = 0;
        _blank_mode = 0; _scale_factor = 0;
    }

    // Adopted streams: start the tracked pread offset at the position the
    // Fortran runtime CURRENTLY is.  resync_adopted_read_offset() re-queries
    // the runtime's logical position (FTELL/FLUSH+ftell) so a native
    // Fortran READ that advanced the unit between two converted reads is
    // picked up — the offset the previous converted read published is only
    // authoritative while no native I/O intervened (gap_unf_alt_read_cpp_
    // fortran: two interleaved rounds).  Seeded by
    // unit_manager._sync_fortran_unit on adoption; formatted reads reuse the
    // same republished offset.
    void _init_pread_base() {
        if (unit_num != 0) {
            try {
                if (units().is_adopted_unit(unit_num))
                    _pread_base = units().resync_adopted_read_offset(unit_num);
            } catch (...) {}
        }
    }

    read_builder(const read_builder&) = delete;
    read_builder& operator=(const read_builder&) = delete;
    read_builder(read_builder&& other) noexcept
        : fp(other.fp), _info(other._info), owns_fp(other.owns_fp), fmt(other.fmt),
          _owned_fmt(std::move(other._owned_fmt)), _fmt_owned(other._fmt_owned),
          is_unformatted(other.is_unformatted), end_label(other.end_label),
          err_label(other.err_label), iostat_ptr(other.iostat_ptr), read_error(other.read_error),
          dtio_error(other.dtio_error),
          end_of_file(other.end_of_file),
          direct_record_error(other.direct_record_error), rec_num(other.rec_num),
          unit_num(other.unit_num), _direct_seek_done(other._direct_seek_done),
          _src(other._src), _src_len(other._src_len), _src_pos(other._src_pos),
          _owned_src(std::move(other._owned_src)),
          _src_owned(other._src_owned),
          _fmem_buf(other._fmem_buf),
          item_index(other.item_index), n_specs(other.n_specs), specs_parsed(other.specs_parsed),
          _reversion_start(other._reversion_start),
          _dt_spec(other._dt_spec),
          _cached_rfmt(other._cached_rfmt),
          _record_offset(other._record_offset), _record_len(other._record_len),
          _record_ended_with_nl(other._record_ended_with_nl),
          _record_consumed(other._record_consumed),
          _blank_mode(other._blank_mode),
          _scale_factor(other._scale_factor),
          _unformatted_rec_data_size(other._unformatted_rec_data_size),
          _unformatted_rec_start_pos(other._unformatted_rec_start_pos),
          _unf_bytes_read(other._unf_bytes_read),
          _unformatted_rec_marker_read(other._unformatted_rec_marker_read),
          _fmt_dt_cached(other._fmt_dt_cached),
          _unf_short_record(other._unf_short_record),
          _unf_corrupt(other._unf_corrupt),
          _adv_no(other._adv_no), eor_label(other.eor_label),
          size_out(other.size_out),
          _nonadv_active(other._nonadv_active), _nonadv_base(other._nonadv_base),
          _eor_cond(other._eor_cond),
          _rejected(other._rejected), _reject_code(other._reject_code),
          _reject_msg(other._reject_msg), iomsg_ptr(other.iomsg_ptr),
          _pread_base(other._pread_base),
          _list_buf_base(other._list_buf_base),
          _list_buf_pos(other._list_buf_pos),
          _list_buf_len(other._list_buf_len),
          _list_push(other._list_push),
          _list_eof(other._list_eof),
          _list_err(other._list_err) {
        other._fmem_buf = nullptr;
        if (_fmt_owned) fmt = _owned_fmt.c_str();
        other._fmt_owned = false;
        if (_src_owned) { _src = _owned_src.data(); _src_len = _owned_src.size(); }
        std::memcpy(_record_buf, other._record_buf, sizeof(_record_buf));
        r_specs = std::move(other.r_specs);
        r_decimals = std::move(other.r_decimals);
        _spec_widths = std::move(other._spec_widths);
        _spec_record_break = std::move(other._spec_record_break);
        _spec_x_skip = std::move(other._spec_x_skip);
        _spec_tab_col = std::move(other._spec_tab_col);
        other.n_specs = 0;  // source is moved-from: spec vectors are empty
        other._cached_rfmt = nullptr;
        other._info = nullptr;
        other.fp = nullptr;
        other.owns_fp = false;
        other.iostat_ptr = {};  // move semantics: source no longer owns it
        other.iomsg_ptr = {};
        other.size_out = {};
        // The moved-from builder must not run its completion pass: it would
        // report SIZE=/IOSTAT= for a statement that has not executed yet.
        other._nonadv_done = true;
        other._finished = true;
        other._pread_base = -1; // source must not write the offset back
        other._src = nullptr;
        other._src_pos = 0;
    }
    read_builder& operator=(read_builder&& other) noexcept {
        if (this != &other) {
            if (owns_fp && fp) fclose(fp);
            if (_fmem_buf) { delete[] _fmem_buf; _fmem_buf = nullptr; }
            fp = other.fp; _info = other._info; other._info = nullptr; owns_fp = other.owns_fp; fmt = other.fmt;
            _owned_fmt = std::move(other._owned_fmt);
            _fmt_owned = other._fmt_owned;
            if (_fmt_owned) fmt = _owned_fmt.c_str();
            other._fmt_owned = false;
            is_unformatted = other.is_unformatted;
            end_label = other.end_label; err_label = other.err_label;
            iostat_ptr = other.iostat_ptr;
            other.iostat_ptr = {};  // move semantics: source no longer owns it
            other.iomsg_ptr = {};
            other.size_out = {};
            other._nonadv_done = true;
            other._finished = true;
            read_error = other.read_error;
            dtio_error = other.dtio_error;
            end_of_file = other.end_of_file;
            rec_num = other.rec_num;
            unit_num = other.unit_num;
            direct_record_error = other.direct_record_error;
            item_index = other.item_index; n_specs = other.n_specs;
            specs_parsed = other.specs_parsed;
            _record_offset = other._record_offset;
            _record_len = other._record_len;
            _blank_mode = other._blank_mode;
            _scale_factor = other._scale_factor;
            _record_ended_with_nl = other._record_ended_with_nl;
            _record_consumed = other._record_consumed;
            _unformatted_rec_data_size = other._unformatted_rec_data_size;
            _unformatted_rec_start_pos = other._unformatted_rec_start_pos;
            _unf_bytes_read = other._unf_bytes_read;
            _unformatted_rec_marker_read = other._unformatted_rec_marker_read;
            _fmt_dt_cached = other._fmt_dt_cached;
            _unf_short_record = other._unf_short_record;
            _unf_corrupt = other._unf_corrupt;
            _rejected = other._rejected;
            _reject_code = other._reject_code;
            _reject_msg = other._reject_msg;
            iomsg_ptr = other.iomsg_ptr;
            _direct_seek_done = other._direct_seek_done;
            _adv_no = other._adv_no; eor_label = other.eor_label;
            size_out = other.size_out;
            _nonadv_active = other._nonadv_active;
            _nonadv_base = other._nonadv_base;
            _eor_cond = other._eor_cond;
            _reversion_start = other._reversion_start;
            _dt_spec = other._dt_spec;
            _pread_base = other._pread_base;
            other._pread_base = -1; // source must not write the offset back
            _list_buf_base = other._list_buf_base;
            _list_buf_pos = other._list_buf_pos;
            _list_buf_len = other._list_buf_len;
            _list_push = other._list_push;
            _list_eof = other._list_eof;
            _list_err = other._list_err;
            _cached_rfmt = other._cached_rfmt;
            other._cached_rfmt = nullptr;
            _owned_src = std::move(other._owned_src);
            _src_owned = other._src_owned;
            _fmem_buf = other._fmem_buf;
            other._fmem_buf = nullptr;
            if (_src_owned) { _src = _owned_src.data(); _src_len = _owned_src.size(); }
            std::memcpy(_record_buf, other._record_buf, sizeof(_record_buf));
            r_specs = std::move(other.r_specs);
            r_decimals = std::move(other.r_decimals);
            _spec_widths = std::move(other._spec_widths);
            _spec_record_break = std::move(other._spec_record_break);
            _spec_x_skip = std::move(other._spec_x_skip);
            _spec_tab_col = std::move(other._spec_tab_col);
            other.n_specs = 0;  // source is moved-from: spec vectors are empty
            other.fp = nullptr; other.owns_fp = false;
        }
        return *this;
    }

    // Parse the original Fortran format string to find '/' record breaks
    // and map them to spec indices.  This is separate from
    // _parse_format_specs() because the scanf-format translation loses the
    // '/' distinction.
    //
    // Also computes the format reversion point: Fortran reverts an exhausted
    // format to the start of the INNERMOST format group, not to the format
    // start.  (3I8,/,(10E13.6)) therefore resumes at spec index 3 on each
    // reversion, so a long implied-DO keeps reading E13.6 fields instead of
    // misparsing them as I8.
    void _parse_record_breaks() {
        if (!fmt) return;
        // Sized by the spec count established by _parse_format_specs();
        // both parsers walk the same Fortran format and must agree.
        _spec_record_break.assign(n_specs, 0);
        _spec_x_skip.assign(n_specs, 0);
        _spec_tab_col.assign(n_specs, -1);
        const char* p = fmt;
        int spec_count = 0;
        int pending_x = 0;   // X-editing width accumulated before the next data spec
        int pending_tab = -1; // Tn's absolute column, -1 when not positioned
        int depth = 0;       // group nesting depth (outer format paren = depth 1)
        int innermost_start = -1;  // spec index at the innermost nested group start

        // A REPEATED GROUP (`3(2x,i4/)`) must be walked once per repetition:
        // every iteration carries its own edit descriptors AND its own '/'
        // record breaks.  The group body is scanned positionally, so a body
        // that starts after '(' can be re-scanned by resetting the cursor to
        // it.  The outermost paren is the format container; a group reached
        // from inside is the reversion point.
        std::function<void(int)> scan_body = [&](int reps) {
            const char* body_start = p;
            for (int r = 0; r < reps; ++r) {
                p = body_start;
                while (*p && *p != ')') {
                    if (*p == ',' || *p == ' ') { p++; continue; }
                    if (*p == '/') {
                        // '/' means a record break before the NEXT data item.
                        // A new record starts at offset 0, so the X
                        // accumulation resets as well.  COUNTED, not flagged:
                        // consecutive record terminators ('.../ /...', e.g.
                        // the '/' at the end of a repeated group followed by
                        // the '/' that separates groups) skip through an
                        // empty record, so one spec can need two advances.
                        if (spec_count < n_specs) _spec_record_break[spec_count]++;
                        pending_x = 0;
                        p++;
                        continue;
                    }
                    // Skip optional sign for P scale factor
                    if (*p == '+' || *p == '-') {
                        p++;
                    }
                    // Read repeat count
                    int repeat = 0;
                    while (*p >= '0' && *p <= '9') { repeat = repeat * 10 + (*p - '0'); p++; }
                    bool unlimited = false;
                    if (*p == '*') { unlimited = true; p++; }
                    if (repeat == 0) repeat = 1;
                    if (!*p) return;
                    if (*p == '(') {
                        // A GROUP, repeated `repeat` times (unlimited groups
                        // are driven by format reversion, one pass here).
                        p++;
                        depth++;
                        if (depth >= 2) innermost_start = spec_count;
                        scan_body(unlimited ? 1 : repeat);
                        if (*p == ')') p++;
                        depth--;
                        continue;
                    }
                    char c = (char)toupper((unsigned char)*p);
                    // BN / BZ are blank-interpretation MODIFIERS, not the
                    // BINARY edit descriptor Bw that this scan now counts;
                    // the p[1] guard keeps the scan inside the string.
                    if (c == 'B' && p[1] &&
                        (toupper((unsigned char)p[1]) == 'N' ||
                         toupper((unsigned char)p[1]) == 'Z')) {
                        p += 2;   // BN / BZ blank modifier — no data item
                        continue;
                    }
                    // DT [iotype] [(v_list)] — the DEFINED-I/O descriptor
                    // (F2018 13.7.6).  It consumes one data item, so it must
                    // be counted here or the spec index and the item index
                    // drift apart (the scanf translator emits one "%dt").
                    if (c == 'D' && toupper((unsigned char)p[1]) == 'T') {
                        p += 2;
                        while (*p == ' ') p++;
                        if (*p == '\'' || *p == '"') {
                            char q = *p++;
                            while (*p && *p != q) p++;
                            if (*p) p++;
                        } else {
                            while (*p && (std::isalnum((unsigned char)*p) || *p == '_')) p++;
                        }
                        while (*p == ' ') p++;
                        if (*p == '(') {
                            int dep = 0;
                            while (*p) {
                                if (*p == '(') dep++;
                                else if (*p == ')' && --dep == 0) { p++; break; }
                                p++;
                            }
                        }
                        for (int rep = 0; rep < repeat; rep++)
                            if (spec_count + rep < n_specs) {
                                _spec_x_skip[spec_count + rep] =
                                    (rep == 0) ? pending_x : 0;
                                _spec_tab_col[spec_count + rep] =
                                    (rep == 0) ? pending_tab : -1;
                            }
                        spec_count += repeat;
                        pending_x = 0;
                        pending_tab = -1;
                        continue;
                    }
                    if (c == 'I' || c == 'F' || c == 'E' || c == 'D' ||
                        c == 'A' || c == 'L' || c == 'G' ||
                        c == 'B' || c == 'O' || c == 'Z') {
                        // Data edit descriptor → consumes spec_count items.
                        // Kept in sync with the descriptors that
                        // fortran_format_to_scanf actually emits (the scanf
                        // translation is the consumer authority).
                        p++;
                        while (*p == ' ') p++;  // blanks are ignored
                        // DT is the DERIVED-TYPE descriptor (F2018 13.7.6) —
                        // ONE item, with an optional char-string and an
                        // optional parenthesized v-list that are part of it,
                        // never further descriptors (the translator emits one
                        // marker spec for it; see _ffmt_translate_level).
                        if (c == 'D' && (*p == 'T' || *p == 't')) {
                            p++;
                            while (*p == ' ') p++;
                            if (*p == '\'' || *p == '"') {
                                char _q = *p++;
                                while (*p && *p != _q) p++;
                                if (*p) p++;
                            }
                            while (*p == ' ') p++;
                            if (*p == '(') {
                                int _depth = 0;
                                do {
                                    if (*p == '(') _depth++;
                                    else if (*p == ')') _depth--;
                                    p++;
                                } while (*p && _depth > 0);
                            }
                            if (spec_count < n_specs) {
                                _spec_x_skip[spec_count] = pending_x;
                                _spec_tab_col[spec_count] = pending_tab;
                            }
                            spec_count += 1;
                            pending_x = 0;
                            pending_tab = -1;
                            continue;
                        }
                        while (*p >= '0' && *p <= '9') p++; // width
                        if (*p == '.') { p++; while (*p >= '0' && *p <= '9') p++; } // decimals
                        // The `E<digits>` suffix belongs to THIS descriptor
                        // (see _ffmt_skip_exp_width).
                        if (c == 'E' || c == 'D' || c == 'G')
                            _ffmt_skip_exp_width(p);
                        for (int rep = 0; rep < repeat; rep++)
                            // A repeat count expands to independent edit
                            // descriptors (1X,2A1 == 1X,A1,A1): the
                            // accumulated X-skip applies only to the first
                            // instance — the X edit is a single point in
                            // the format-control stream, executed once.
                            if (spec_count + rep < n_specs) {
                                _spec_x_skip[spec_count + rep] =
                                    (rep == 0) ? pending_x : 0;
                                _spec_tab_col[spec_count + rep] =
                                    (rep == 0) ? pending_tab : -1;
                            }
                        spec_count += repeat;
                        pending_x = 0;
                        pending_tab = -1;
                    } else if (c == 'X') {
                        p++;
                        // X skip: accumulate width for the next data spec
                        pending_x += repeat;
                    } else if (c == 'T') {
                        // Tn / TLn / TRn position the record cursor.  Tn is
                        // ABSOLUTE (F2018 13.7.4: "the next character is
                        // transferred to or from position n of the record"),
                        // so it cannot ride in the relative X count; TLn and
                        // TRn are relative — backwards and forwards — and do.
                        p++;
                        char _m = (char)toupper((unsigned char)*p);
                        bool _tl = (_m == 'L'), _tr = (_m == 'R');
                        if (_tl || _tr) p++;
                        while (*p == ' ') p++;
                        int _col = 0;
                        while (*p >= '0' && *p <= '9') {
                            _col = _col * 10 + (*p - '0'); p++;
                        }
                        if (_tl) pending_x -= _col;
                        else if (_tr) pending_x += _col;
                        else pending_tab = (_col > 0 ? _col - 1 : 0);
                    } else if (c == 'P') {
                        p++;
                        // scale factor: no spec counted
                    } else if (c == 'H') {
                        p++;
                        // Hollerith: skip repeat chars (also skipped in the record)
                        int hc = repeat;
                        while (*p && hc > 0) { p++; hc--; }
                        pending_x += repeat;
                    } else if (c == '\'' || c == '"') {
                        // String literal: its characters occupy input width
                        // and are skipped in the record, like X editing.
                        char q = c; p++;
                        const char* lit_start = p;
                        while (*p && *p != q) p++;
                        pending_x += (int)(p - lit_start);
                        if (*p) p++;
                    } else if (c == ':' || c == '$') {
                        p++;
                    } else {
                        // Unknown: skip char
                        p++;
                    }
                }
            }
            if (*p == ')') p++;
        };

        if (*p == '(') { p++; depth++; scan_body(1); }
        else scan_body(1);
        // Reversion point: innermost nested group if any, else format start.
        if (innermost_start >= 0 && innermost_start < n_specs)
            _reversion_start = innermost_start;
        else
            _reversion_start = 0;
    }

    // The radix a data-editable descriptor's field is written in: 10 for a
    // decimal descriptor, 2/8/16 for Bw/Ow/Zw (the read converter appends
    // the radix as the spec's last character — see fortran_format_to_scanf).
    int _field_radix(int idx) const {
        if (idx < 0 || idx >= (int)_r_specs().size()) return 10;
        const std::string& sp = _r_specs()[idx];
        if (sp.empty()) return 10;
        switch (sp.back()) {
            case 'b': return 2;
            case 'o': return 8;
            case 'z': return 16;
            default: return 10;
        }
    }

    // A DT edit descriptor edits its item through the item's OWN defined-I/O
    // procedure, naming it in the format (F2018 13.7.6).  This transpiler
    // lowers a defined-I/O transfer to a direct call on that procedure, so a
    // DT descriptor that reaches the runtime is always editing an item that
    // has none — an intrinsic item, which is exactly the condition gfortran
    // reports: 5006 with "Missing DTIO procedure or intrinsic type passed
    // for item N in formatted transfer", followed by the format text and a
    // caret under the descriptor.  The statement ends at that item.
    //
    // The spec the translator emits for DT is the marker "%<col>T": <col> is
    // the caret's 0-based column (it rides in the width slot, which no
    // numeric conversion reads because this spec is never scanf-converted).
    bool _dt_spec_error() {
        if (read_error || end_of_file || _rejected) return false;
        if (item_index < 0 || item_index >= (int)_r_specs().size()) return false;
        const std::string& sp = _r_specs()[item_index];
        if (sp.size() < 2 || sp[0] != '%' || sp.back() != 'T') return false;
        _dt_spec = item_index;
        read_error = true;
        return true;
    }

    void _parse_format_specs() {
        // Build scanf format from Fortran format, then split into individual specs
        std::string full = fortran_format_to_scanf(fmt);
        // Reserve the spec vectors (one entry per '%' in the scanf string) so
        // the push_backs below don't realloc — measured _M_realloc_insert at
        // ~1% of D06 instructions on format-cache misses.
        {
            int est = 0;
            for (const char* q = full.c_str(); *q; ++q) if (*q == '%') est++;
            if (est > 0) {
                _spec_widths.reserve((size_t)est);
                r_decimals.reserve((size_t)est);
                r_specs.reserve((size_t)est);
            }
        }
        const char* s = full.c_str();
        while (*s) {
            if (*s == '%') {
                const char* start = s++;
                int w = 0;
                while (*s && *s >= '0' && *s <= '9') { w = w * 10 + (*s - '0'); s++; }
                _spec_widths.push_back(w);
                if (*s && (*s == '.')) {
                    s++; // skip dot
                    while (*s && *s >= '0' && *s <= '9') s++;
                }
                if (*s) {
                    if ((*s == 'l' || *s == 'L') && *(s+1) && std::isalpha((unsigned char)*(s+1)))
                        s += 2;
                    else if (*s == 'd' && s[1] == 't')
                        s += 2;   // %dt — the DEFINED-I/O descriptor, one word
                    else if (*s == '*')
                        s += 3; // %*c (skip)
                    else
                        s++;
                }
                // Parse _N decimal suffix (stored in r_decimals, removed from r_specs)
                int dec = 0;
                const char* dec_start = s;
                if (*s == '_') {
                    s++;
                    while (*s && *s >= '0' && *s <= '9') { dec = dec * 10 + (*s - '0'); s++; }
                }
                r_decimals.push_back(dec);
                // Store spec WITHOUT the _N suffix
                r_specs.push_back(std::string(start, dec_start - start));
                n_specs++;
            } else {
                s++;
            }
        }
    }

    bool ok() {
        _finish_nonadv();
        return !read_error && !_unf_short_record && !_unf_corrupt && !_rejected;
    }
    // The end-of-record condition a NON-ADVANCING statement reports through
    // its EOR= label (F2018 12.6.4.5).  An advancing statement has no such
    // condition.
    bool eor() { _finish_nonadv(); return _eor_cond; }
    bool was_eof() const { return end_of_file; }
    // Read one sequential record into _record_buf, returning the number of
    // bytes read (trailing newline excluded), or 0 when the stream is at
    // EOF/error (caller distinguishes via feof()/ferror()).
    // Unlike fgets()+strlen(), this counts NUL bytes, so the true record
    // length is known for binary (Hollerith A4/A8) data.
    int _read_sequential_record() {
        end_of_file = false;
        if (_src) {
            // Internal-source mode: copy the next record (up to newline or
            // end of buffer) straight from _src — no FILE* stream involved.
            // Mirror the FILE* (fmemopen) semantics: feof() becomes true
            // once the buffer is consumed, so callers checking end_of_file
            // (or the destructor's iostat decision) see the same exhaustion
            // signal.  gfortran's internal-file padding overrides this to
            // iostat=0 downstream; ifort reports EOF (-1).
            int n = 0;
            bool saw_nl = false;
            while (_src_pos < _src_len && n < (int)sizeof(_record_buf) - 1) {
                char c = _src[_src_pos++];
                if (c == '\n') { saw_nl = true; break; }
                _record_buf[n++] = c;
            }
            _record_buf[n] = '\0';
            _record_ended_with_nl = saw_nl;
            // EOF only when a record read attempt finds nothing left (the
            // FILE* path's fgetc returns EOF only on a read past the end,
            // not after consuming the final bytes of a successful record).
            if (n == 0 && !saw_nl && _src_pos >= _src_len) end_of_file = true;
            return n;
        }
        if (!_info && unit_num != 0 && units().is_adopted_unit(unit_num)) {
            // Adopted Fortran-runtime stream (dup+fdopen of the runtime's
            // fd): read via pread at a tracked offset WITHOUT moving the
            // shared kernel file offset.  The gfortran runtime tracks its
            // own logical position; if C++ advanced the fd offset, a later
            // Fortran REWIND would be a no-op against the stale runtime
            // state and subsequent Fortran reads would start mid-file
            // (gap_mixed_io_rewind / MYSTRAN IS_THIS_A_RESTART → ERROR
            // 1011 NO CEND ENTRY).  Re-align the tracked offset whenever
            // the Fortran side moved the fd (REWIND → 0, its own reads).
            int fd = fileno(fp);
            int64_t off = units().adopted_read_offset(unit_num);
            // NEVER move the shared kernel file offset while reading an
            // adopted stream: the gfortran runtime tracks its own logical
            // position and REWIND/BACKSPACE act on it.  If C++ advanced
            // the fd offset, a Fortran REWIND is a no-op against the stale
            // runtime state and later Fortran reads start mid-file
            // (gap_mixed_io_rewind / MYSTRAN IS_THIS_A_RESTART → ERROR
            // 1011 NO CEND ENTRY).  pread reads at a tracked offset; the
            // fd offset stays exactly where the Fortran runtime left it.
            bool saw_nl = false;
            // Read the record in ONE pread (up to the buffer size), then scan
            // the chunk for the newline.  The earlier per-byte pread loop did
            // a syscall PER CHARACTER — a 56K-syscall storm on bulk-data decks
            // (measured: NASTRAN D06 input read = 56,214 one-byte read()
            // syscalls vs Fortran's 3,580 total).  pread never moves the
            // shared kernel offset, so the adopted-stream contract holds.
            int n = 0;
            if (off >= 0) {
                ssize_t want = (ssize_t)sizeof(_record_buf) - 1;
                ssize_t got = pread(fd, _record_buf, (size_t)want, off);
                if (got > 0) {
                    for (ssize_t i = 0; i < got; ++i) {
                        if (_record_buf[i] == '\n') { saw_nl = true; n = (int)i; break; }
                        n = (int)i + 1;
                    }
                }
            }
            _record_buf[n] = '\0';
            _record_ended_with_nl = saw_nl;
            // Advance past the record INCLUDING its newline (fgetc consumes
            // the '\n'; pread must too).
            units().set_adopted_read_offset(unit_num, off + n + (saw_nl ? 1 : 0));
            // Distinguish EOF from an empty line: a probe read at the
            // tracked offset returns 0 bytes only past the file end.
            end_of_file = false;
            if (n == 0 && !saw_nl) {
                char probe;
                end_of_file = (pread(fd, &probe, 1, off) <= 0);
            }
            return n;
        }
        int n = 0;
        bool saw_nl = false;
        // Dispatch on the per-unit read strategy (see UnitInfo::rd_fgets_mode).
        // The first read on a unit goes through the fread+rewind reader; after
        // it, whether libc retained read-ahead (rdptr < rdend) tells the two
        // stream regimes apart and the faster reader is cached for the rest.
        int* mode_ptr = nullptr;
        if (__builtin_expect(_info != nullptr, 1)) {
            mode_ptr = &_info->rd_fgets_mode;
        } else if (unit_num != 0 && units().is_connected(unit_num)) {
            try { mode_ptr = &units().get_info(unit_num).rd_fgets_mode; }
            catch (...) { mode_ptr = nullptr; }
        }
        int mode = (mode_ptr && *mode_ptr >= 0) ? *mode_ptr
                   : (mode_ptr ? -1 : 0);   // undecided (-1) or no-unit (0=fread)
        bool just_decided = false;
        if (mode == 1) {
            // Normal buffered stream: fgets reads one line via libc's buffer.
            // NUL-safe (memchr finds the newline over raw bytes).  Pre-zero the
            // buffer so a stale '\n' past fgets' terminator can't fake a
            // record boundary.
            const bool track_fmt = (_info != nullptr && _info->is_sequential
                                    && !_info->is_unformatted && !_info->is_stream
                                    && !_info->is_adopted && !_info->registered_with_fortran
                                    && _info->dtio_child_depth == 0
                                    && rec_num == 0 && !_adv_no && !_nonadv_active);
            if (track_fmt && _info->fmt_read_pos < 0) {
                _info->fmt_read_pos = ftell(fp);
            }
            memset(_record_buf, 0, sizeof(_record_buf));
            if (fgets(_record_buf, (int)sizeof(_record_buf), fp) == nullptr) {
                if (_info) _info->invalidate_fmt_read_cache();
                _record_buf[0] = '\0';
                _record_ended_with_nl = false;
                return 0;
            }
            char* nl = static_cast<char*>(memchr(_record_buf, '\n', sizeof(_record_buf)));
            if (nl != nullptr) {
                const long raw_bytes = static_cast<long>(nl - _record_buf) + 1;
                if (track_fmt && _info->fmt_read_pos >= 0) {
                    _info->last_fmt_rec_start = _info->fmt_read_pos;
                    _info->fmt_read_pos += raw_bytes;
                } else if (_info) {
                    _info->invalidate_fmt_read_cache();
                }
                n = (int)(nl - _record_buf);
                saw_nl = true;
                // A CR immediately before the newline is a DOS record
                // TERMINATOR, not data (gfortran's extension): a record
                // written as '1'//achar(13) is the value 1, and the field's
                // trailing '\r' would otherwise make the numeric parse fail.
                if (n > 0 && _record_buf[n - 1] == '\r') _record_buf[--n] = '\0';
            } else if (!feof(fp)) {
                if (_info) _info->invalidate_fmt_read_cache();
                n = (int)strlen(_record_buf);
                if (n < (int)sizeof(_record_buf) - 1) n = (int)sizeof(_record_buf) - 1;
                saw_nl = false;
            } else {
                if (_info) _info->invalidate_fmt_read_cache();
                n = (int)strlen(_record_buf);
                saw_nl = false;
            }
            _record_ended_with_nl = saw_nl;
            return n;
        }
        if (_info) _info->invalidate_fmt_read_cache();
        // fread + rewind reader (broken-stream regime, or the first read on a
        // unit before the mode is decided).
        while (n < (int)sizeof(_record_buf) - 1) {
            size_t want = (size_t)(sizeof(_record_buf) - 1 - n);
            if (want > 4096) want = 4096;
            size_t got = fread(_record_buf + n, 1, want, fp);
            if (got == 0) break;  // EOF / error
            size_t i = 0;
            for (; i < got; ++i) {
                if (_record_buf[n + i] == '\n') {
                    saw_nl = true;
                    if (i + 1 < got) {
                        long pos = ftell(fp);
                        long back = (long)(got - (i + 1));
                        fseek(fp, pos - back, SEEK_SET);
                    }
                    break;
                }
            }
            n += (int)i;
            if (saw_nl) break;
        }
        _record_buf[n] = '\0';
        if (saw_nl && n > 0 && _record_buf[n - 1] == '\r')
            _record_buf[--n] = '\0';
        _record_ended_with_nl = saw_nl;
        // First read: decide the regime.  A NORMAL buffered stream keeps libc
        // read-ahead after a bulk fread (rdptr < rdend); a stream whose
        // read-ahead never persists does not (fread bypasses its empty buffer).
        if (mode_ptr && *mode_ptr < 0) {
#if defined(__GLIBC__) && !defined(_WIN32)
            *mode_ptr = (fp->_IO_read_ptr < fp->_IO_read_end) ? 1 : 0;
#else
            *mode_ptr = 0;
#endif
            just_decided = true;
            (void)just_decided;
        }
        return n;
    }
    // Read and discard one record (for READ with no data items).
    // After this call, was_eof() reflects EOF status.
    void _consume_record() {
        _record_consumed = true;
        if (!fp && !_src) {
            // Unopened unit: always an error condition (not EOF)
            read_error = true;
            end_of_file = false;
            return;
        }
        if (_reject_rec_on_sequential()) {
            // REC= requires a DIRECT connection (F2018 12.5.3.1: the
            // specifier "shall not appear unless the connection is ...
            // direct"), so a sequential connection makes the statement an
            // ERROR, never a transfer.  Seeking and reading the file anyway
            // answered IOSTAT 0 — and an unopened unit is implicitly given a
            // SEQUENTIAL connection, which is exactly the state this case
            // starts in (measured: read_rec_iostat's ``read(11, rec=21,
            // iostat=ios, err=15)`` fell through instead of taking ERR=).
            return;
        }
        if (rec_num != 0) {
            // Direct access
            _seek_to_record();
            auto& _rd_info = units().get_info(unit_num);
            int _rlen = _rd_info.recl > 0 ? _rd_info.recl : (int)sizeof(_record_buf) - 1;
            if (_rlen > (int)sizeof(_record_buf) - 1) _rlen = sizeof(_record_buf) - 1;
            size_t _got = fread(_record_buf, 1, _rlen, fp);
            _record_buf[_got] = '\0';
            _record_len = (int)_got;
            if (_got == 0) {
                end_of_file = feof(fp) != 0;
                if (!end_of_file) {
                    read_error = true;
                    iostat_ptr.assign((rec_num != 0) ? 5001 : 5005);
                }
            } else {
                clearerr(fp);
            }
        } else if (is_unformatted) {
            // An UNFORMATTED record has no newline: its extent comes from
            // its own header marker (F2018 12.5.3.4.1, 19.5.3.3), so the
            // FORMATTED reader in the branches below cannot find its end —
            // in a binary file its "line" runs to the next 0x0A byte
            // anywhere, or, with none in the buffer, to the whole file.
            // Measured on MYSTRAN's UTIL/READ_L5A_UG_FOR_SUBCASE.f90, which
            // skips ``(ISUB-1)*NDOFG`` records with a bare
            // ``READ(L5A,IOSTAT=IOCHK)`` to reach a later subcase's
            // displacement vector: the first skip consumed the entire .L5A
            // file and every READ after it reported
            //
            //   *ERROR 904: EOF/EOR WITH IOSTAT = -1 ... READING FROM THE
            //   FOLLOWING FILE ON RECORD NUMBER 1
            //
            // A data transfer statement with no I/O list still performs a
            // record advance (F2018 12.6.4.2); on a sequential unformatted
            // connection that advance is one whole record.
            //
            // STREAM access has no record markers, so there is no record
            // for an empty read to advance past — it is a no-op there.
            if (_is_stream()) {
                _unformatted_rec_marker_read = true;
                clearerr(fp);
            } else {
                _unformatted_read_marker();
                if (!end_of_file) {
                    _skip_unformatted_record_body();
                    _unf_record_advanced = true;
                }
            }
        } else if (_src) {
            _record_len = _read_sequential_record();
            if (_record_len == 0 && end_of_file) {
                end_of_file = true;
            }
        } else {
            _record_len = _read_sequential_record();
            // An EMPTY record terminates with its newline: it is a record
            // of nothing, not end-of-file, even though the read-ahead has
            // already set feof() past that newline.
            if (_record_len == 0 && !_record_ended_with_nl
                    && (feof(fp) || end_of_file)) {
                end_of_file = true;
            } else if (ferror(fp)) {
                read_error = true;
                iostat_ptr.assign(5005);
            } else {
                clearerr(fp);
            }
        }
    }
    // ── Read next sequential record from fp into _record_buf ──
    // (used for '/' record breaks and format reversion).
    // Returns true on success, false on EOF/error (sets flags).
    bool _read_next_record() {
        _record_buf[0] = '\0';
        _record_len = 0;
        if (_reject_rec_on_sequential()) {
            // Same rule as ``_consume_record``: REC= on a sequential
            // connection is an error, not a transfer.
            return false;
        }
        if (rec_num != 0) {
            rec_num++;
            _seek_to_record();
            auto& _ri = units().get_info(unit_num);
            int _rl = _ri.recl > 0 ? _ri.recl : (int)sizeof(_record_buf) - 1;
            if (_rl > (int)sizeof(_record_buf) - 1) _rl = sizeof(_record_buf) - 1;
            size_t _got = fread(_record_buf, 1, _rl, fp);
            _record_buf[_got] = '\0';
            while (_got > 0 && _record_buf[_got - 1] == ' ') _record_buf[--_got] = '\0';
            _record_len = (int)_got;
            if (_got == 0) {
                end_of_file = feof(fp) != 0;
                if (end_of_file) iostat_ptr.assign(iostat_end);
                else {
                    read_error = true;
                    iostat_ptr.assign((rec_num != 0) ? 5001 : 5005);
                }
                return false;
            }
            clearerr(fp);
        } else if (_src) {
            _record_len = _read_sequential_record();
            if (_record_len == 0 && end_of_file) {
                end_of_file = true;
                iostat_ptr.assign(iostat_end);
                return false;
            }
        } else {
            _record_len = _read_sequential_record();
            // An EMPTY record terminates with its newline: it is a record
            // of nothing, not end-of-file, even though the read-ahead has
            // already set feof() past that newline.
            if (_record_len == 0 && !_record_ended_with_nl
                    && (feof(fp) || end_of_file)) {
                end_of_file = true;
                iostat_ptr.assign(iostat_end);
                return false;
            }
            if (ferror(fp)) {
                read_error = true;
                iostat_ptr.assign(5005);
                return false;
            }
            clearerr(fp);
        }
        return true;
    }

    read_builder&& rec(int r) {
        rec_num = r;
        // A record number is meaningless on a STREAM connection (F2018
        // 12.5.3.1); refuse the statement with the reference's code and
        // message instead of reading at a bogus offset.
        if (r != 0) {
            try {
                if (units().get_info(unit_num).is_stream) {
                    _rejected = true;
                    _reject_code = 5001;
                    _reject_msg = "Record number not allowed for stream "
                                  "access data transfer";
                }
            } catch (...) {}
        }
        return std::move(*this);
    }

    // ── Is THIS statement a direct-access one on a SEQUENTIAL connection? ──
    // A record number is meaningful only on a DIRECT connection (F2018
    // 12.5.3.1), so REC= on any other connection is an error the statement
    // reports — never a transfer.  The connection's OWN flag is the
    // authority (``UnitInfo::is_sequential``, assigned only by
    // ``set_access``); re-parsing the access string here would be a second
    // statement of the same fact (see the flags' note in unit_manager.h).
    // An unopened unit is implicitly connected as SEQUENTIAL by
    // ``get_transfer_fp``, so it answers true here too — which is what
    // gfortran reports (IOSTAT 5001 for both the implicit and an explicit
    // ``ACCESS='SEQUENTIAL'`` unit, verified against the reference
    // compiler).
    bool _rec_on_sequential_connection() const {
        if (rec_num == 0 || unit_num <= 0) return false;
        UnitInfo* inf = _unit_info();
        return inf && inf->is_sequential;
    }
    // The one statement of the rule, called at the head of every transfer
    // path (no-item, scalar item, array item, record advance).  Rejecting
    // the statement here — rather than merely answering a different IOSTAT
    // afterwards — also keeps the invalid REC= from moving the sequential
    // stream, which is the difference between an error and a silent
    // transfer of the wrong record.
    bool _reject_rec_on_sequential() {
        if (!_rec_on_sequential_connection()) return false;
        read_error = true;
        end_of_file = false;
        return true;
    }
    read_builder&& pos(f2c_i4 p) {
        // Fortran stream POS= is 1-based byte position → C: seek to (p-1).
        // Adopted streams read via pread at _pread_base without moving the
        // shared kernel offset, so update _pread_base directly there.
        if (fp && p > 0) {
            if (_pread_base >= 0) _pread_base = static_cast<int64_t>(p - 1);
            else { fseeko(fp, (off_t)(p - 1), SEEK_SET); clearerr(fp); }
        }
        return std::move(*this);
    }
    read_builder&& pos(f2c_i8 p) {
        if (fp && p > 0) {
            if (_pread_base >= 0) _pread_base = static_cast<int64_t>(p - 1);
            else { fseeko(fp, (off_t)(p - 1), SEEK_SET); clearerr(fp); }
        }
        return std::move(*this);
    }
    read_builder&& unformatted() { is_unformatted = true; return std::move(*this); }

    // ── Advance past the rest of the CURRENT sequential unformatted record ──
    // One statement of the rule, read by both sites that need it: the
    // statement finalizer (which closes a record a transfer under-consumed)
    // and ``_consume_record`` (where the whole statement IS the advance).
    // The two used to say it once, in the finalizer, and the empty READ
    // therefore did the wrong thing entirely — see ``_consume_record``.
    //
    // The record's extent comes from its own header marker; the trailer
    // marker that follows the data is consumed here too, which is what
    // leaves the connection at the start of the NEXT record.
    void _skip_unformatted_record_body() {
        if (!fp || rec_num != 0) return;
        if (_unf_pread()) {
            // Adopted Fortran-runtime stream: do the boundary fixup on the
            // tracked offset via pread (skip remaining data + end marker) so
            // the shared kernel offset is never moved, then publish the
            // offset back to the unit — a later Fortran READ on this
            // descriptor resumes at the physical next record.
            if (_unformatted_rec_data_size > 0) {
                long _consumed = _pread_base - _unformatted_rec_start_pos;
                if (_consumed < _unformatted_rec_data_size)
                    _pread_base = _unformatted_rec_start_pos + _unformatted_rec_data_size;
            }
            int32_t _end_marker = 0;
            _unf_pread_bytes(&_end_marker, sizeof(int32_t));
            // _end_marker should equal _unformatted_rec_data_size; ignore mismatch silently
            try { units().get_info(unit_num).set_unformatted_rec_end(_pread_base); } catch (...) {}
            units().set_adopted_read_offset(unit_num, _pread_base);
        } else {
            if (_unformatted_rec_data_size >= 0 && !end_of_file) {
                if (_unformatted_rec_data_size > 0 && _unf_bytes_read < _unformatted_rec_data_size) {
                    // Under-consumed: skip remaining bytes of the record
                    if (_unformatted_rec_start_pos >= 0) {
                        fseeko(fp, (off_t)(_unformatted_rec_start_pos + _unformatted_rec_data_size), SEEK_SET);
                    } else {
                        fseeko(fp, (off_t)(_unformatted_rec_data_size - _unf_bytes_read), SEEK_CUR);
                    }
                    _unf_bytes_read = _unformatted_rec_data_size;
                }
                // Read and verify end marker (even for 0-byte records)
                int32_t _end_marker = 0;
                size_t _egot = fread(&_end_marker, sizeof(int32_t), 1, fp);
                if (_egot == 1 && _unformatted_rec_start_pos >= 0) {
                    long _end_pos = _unformatted_rec_start_pos + (long)_unformatted_rec_data_size
                                    + (long)sizeof(int32_t);
                    if (UnitInfo* _inf = _unit_info()) _inf->set_unformatted_rec_end(_end_pos);
                    return;
                }
            }
            // Fallback boundary tracking on EOF / error / unknown start
            long _pos = ftell(fp);
            if (_pos >= 0) {
                if (UnitInfo* _inf = _unit_info()) _inf->set_unformatted_rec_end(_pos);
            }
        }
    }

    // ── Before reading unformatted data: read the header marker (4-byte data size) ──
    // STREAM access has no record markers — skip entirely.
    void _unformatted_read_marker() {
        if (_unformatted_rec_marker_read) return;
        if (!fp || rec_num != 0) return;  // direct access doesn't use markers
        if (_is_stream()) { _unformatted_rec_marker_read = true; return; }
        _unformatted_rec_marker_read = true;
        _unf_bytes_read = 0;
        if (_unf_pread()) {
            // Adopted Fortran-runtime stream: pread the marker at the tracked
            // offset — never move the shared kernel offset (see _unf_pread).
            if (_unf_pread_bytes(&_unformatted_rec_data_size, sizeof(int32_t)) != sizeof(int32_t)) {
                _unformatted_rec_data_size = -1;
                end_of_file = true;  // pread past EOF returns 0 bytes
                return;
            }
            _unformatted_rec_start_pos = _pread_base;
        } else {
            size_t _got = fread(&_unformatted_rec_data_size, sizeof(int32_t), 1, fp);
            if (_got != 1) {
                _unformatted_rec_data_size = -1;
                if (feof(fp)) end_of_file = true;
                return;
            }
            if (_info && !_info->is_adopted && !_info->registered_with_fortran
                && !_info->is_stream && _info->is_sequential
                && _info->unformatted_rec_end >= 0) {
                _unformatted_rec_start_pos = _info->unformatted_rec_end
                                             + static_cast<long>(sizeof(int32_t));
            } else {
                _unformatted_rec_start_pos = ftell(fp);  // right after header marker
            }
        }
        if (_unformatted_rec_start_pos < 0) _unformatted_rec_start_pos = 0;
    }

    // True when this builder reads an adopted Fortran-runtime stream via
    // pread at the tracked offset.  The Fortran runtime owns the logical
    // position; reading through stdio would advance the SHARED kernel file
    // offset, desyncing a later Fortran REWIND/READ on the same descriptor
    // (same contract as the formatted _read_sequential_record path).
    bool _unf_pread() const { return _pread_base >= 0 && fp; }

    // pread `n` bytes at the tracked offset and advance it.  Returns bytes
    // actually read (0 at EOF / on error) — the shared kernel offset is
    // never touched.
    size_t _unf_pread_bytes(void* buf, size_t n) {
        void* volatile vbuf = buf;
        ssize_t r = pread(fileno(fp), vbuf, n, _pread_base);
        if (r > 0) _pread_base += r;
        return r < 0 ? 0 : static_cast<size_t>(r);
    }
    // DECIMAL= (F2018 R1215) as a statement specifier.
    template<typename S>
    read_builder&& decimal(const S& v) {
        _set_decimal(v);
        return std::move(*this);
    }
    read_builder&& end(int lbl) { end_label = lbl; return std::move(*this); }
    read_builder&& err(int lbl) { err_label = lbl; return std::move(*this); }
    // ADVANCE='NO' (F2018 12.6.4.5): the statement leaves the connection
    // positioned INSIDE the current record, so the next non-advancing READ
    // continues it.  Resume the pending record now, at construction time —
    // the builder cannot be moved into the generated statement's scope and
    // still know that.
    read_builder&& advance(const char* v) {
        if (v && strcasecmp(v, "NO") == 0) {
            _adv_no = true;
            if (_info) _info->invalidate_fmt_read_cache();
            if (unit_num != 0) {
                try {
                    auto& _i = units().get_info(unit_num);
                    if (_i.nonadv_pending) {
                        _nonadv_active = true;
                        _record_len = _i.nonadv_len;
                        if (_record_len > (int)sizeof(_record_buf) - 1)
                            _record_len = (int)sizeof(_record_buf) - 1;
                        std::memcpy(_record_buf, _i.nonadv_buf, (size_t)_record_len);
                        _record_buf[_record_len] = '\0';
                        _record_offset = _i.nonadv_off;
                        _record_ended_with_nl = true;
                    }
                } catch (...) {}
            }
            _nonadv_base = (size_t)_record_offset;
        }
        return std::move(*this);
    }
    read_builder&& eor(int lbl) { eor_label = lbl; return std::move(*this); }
    template<typename T>
    read_builder&& size(T&& v) { size_out.bind(v); return std::move(*this); }
    template<typename T>
    read_builder&& iostat(T&& v) { iostat_ptr.bind(v); return std::move(*this); }
    // IOMSG= (F2018 R1213): the statement defines it to the message for the
    // error condition it met.  Any CHARACTER object a call site can name
    // answers data()/capacity() (fstring<N>, fstring_view, substr_proxy,
    // common_ref<fstring<N>>).
    template<typename S>
    read_builder&& iomsg(S&& s) {
        iomsg_ptr.bind(s);
        return std::move(*this);
    }

    // ── Bytes left in the CURRENT unformatted sequential record ──
    // -1 when this read is not a sequential unformatted record read (a
    // DIRECT record is bounded by RECL — see ``_unf_direct_remaining`` — and
    // a STREAM has no markers).
    long _unf_seq_remaining() {
        if (end_of_file || rec_num != 0 || _unformatted_rec_data_size < 0) return -1;
        if (_is_stream()) return -1;
        long here = _unf_pread()
                  ? (long)(_pread_base - _unformatted_rec_start_pos)
                  : _unf_bytes_read;
        return (long)_unformatted_rec_data_size - here;
    }

    // ── Bytes left in the CURRENT DIRECT-access record ──
    // -1 when this read is not a direct record read, or the connection states
    // no RECL.
    //
    // A direct-access unformatted record has a FIXED length: every record is
    // RECL storage units long (F2018 12.5.2.6, and RECL= is required for
    // direct access by 12.5.6.12), so the bytes a record can deliver are
    // [rec_start, rec_start + RECL) and nothing beyond them belongs to this
    // transfer.  An input list that asks for more is the statement's own
    // error condition (gfortran 5016), exactly as it is past the trailer
    // marker of a sequential record.
    //
    // Without this bound the read walked straight on into whatever the file
    // held after the record: with a 4-byte record followed by other bytes,
    // ``read (10, rec=1, err=20) i, j`` read BOTH integers and never reached
    // ERR=, so a statement the reference rejects succeeded here (measured:
    // gap_dg_readwrite_unf_direct_eor_1).
    //
    // The record's start is stated in RECL units the same way ``_seek_to_record``
    // positions the stream, and the position is the tracked one for an adopted
    // stream (``_unf_pread``), never the shared kernel offset.
    long _unf_direct_remaining() {
        if (rec_num == 0 || !fp) return -1;
        long recl = 0;
        try { recl = (long)units().get_info(unit_num).recl; }
        catch (...) { return -1; }
        if (recl <= 0) return -1;
        long start = (long)(rec_num - 1) * recl;
        long here = _unf_pread() ? (long)_pread_base : (long)ftell(fp);
        if (here < 0) return -1;
        long rem = start + recl - here;
        return rem < 0 ? 0 : rem;
    }

    // Read up to *n* bytes of the current unformatted record's DATA,
    // stopping at the record boundary: the trailer marker is not data, and
    // reading into it both wrote garbage into the item and desynced the
    // marker chain (measured: a 3-character list over a 1-byte record
    // consumed the marker and the next record's header).  A DIRECT record's
    // boundary is RECL instead of a marker, and it bounds the transfer for
    // the same reason.
    //   - the list asked for more than the record holds  → 5016 (short)
    //   - the file ended inside a record that promised more → 5017 (corrupt)
    size_t _unf_seq_read(void* p, size_t n) {
        long rem = _unf_seq_remaining();
        const bool seq = rem >= 0;
        if (!seq) rem = _unf_direct_remaining();
        if (rem >= 0 && (long)n > rem) {
            n = rem > 0 ? (size_t)rem : 0;
            _unf_short_record = true;
        }
        size_t got = _unf_pread() ? _unf_pread_bytes(p, n)
                                  : detail::raw_fread(p, 1, n, fp);
        if (!_unf_pread() && seq) _unf_bytes_read += static_cast<long>(got);
        // A physical shortfall INSIDE a record whose header promised more
        // is a broken unformatted structure, never end-of-file.  A DIRECT
        // record's shortfall is that record's own error (reported by the
        // caller as DIRECT_READ_SHORT), so the flag stays sequential-only.
        if (got < n && seq) _unf_corrupt = true;
        return got;
    }

    // ── Direct-access seek ──
    // Once per STATEMENT: every item of a direct READ transfers from the
    // SAME record, continuing where the previous item stopped.  Seeking
    // per item sent each item back to the record start, so
    // ``READ(10, rec=1) i, j`` read the first value twice and never
    // noticed a record too short for its list.
    void _seek_to_record() {
        if (rec_num == 0 || !fp) return;
        if (_direct_seek_done) return;
        _direct_seek_done = true;
        if (_info) _info->invalidate_fmt_read_cache();
        auto& info = units().get_info(unit_num);
        if (info.recl > 0) {
            if (_unf_pread()) {
                // Adopted stream: reposition the TRACKED offset, never the
                // shared kernel offset (see _unf_pread).
                _pread_base = (int64_t)(rec_num - 1) * info.recl;
            } else {
                fseeko(fp, (off_t)(rec_num - 1) * info.recl, SEEK_SET);
            }
        }
    }

    // ── Direct-access record read failures ──
    // A READ of a record number beyond the end of the file is an I/O error,
    // not an end-of-file condition: Fortran transfers control to the ERR=
    // branch and sets a positive compiler-specific IOSTAT (gfortran 5002,
    // ifort 36).  fread() returning 0 right after _seek_to_record() means
    // the requested record does not exist.
    void _direct_record_oob() {
        if (rec_num == 0) return;
        read_error = true;
        end_of_file = false;
        direct_record_error = DIRECT_READ_OOB;
    }
    // A record that exists but is shorter than the requested data items is
    // likewise an I/O error (ERR= branch): gfortran sets IOSTAT 5016
    // (ERROR_READ_SHORT), distinct from OOB's 5002.  fread() returning a
    // positive count below the requested item count means the record ended
    // mid-read.
    void _direct_record_short() {
        if (rec_num == 0) return;
        read_error = true;
        end_of_file = false;
        direct_record_error = DIRECT_READ_SHORT;
    }

    // ── Comma operator: read each item ──
    // ── Array read (Fortran DIMENSION) ──
    //
    // ONE overload for every array representation, constrained on the shape a
    // read needs — ``data()`` returning a pointer plus ``capacity()`` — so a
    // new array family cannot silently fall through to the SCALAR overload
    // below and read ONE element where the source read a whole array.
    //
    // The shape test ALONE is not the predicate, because f2c's own string
    // types answer it too: a ``fstring<8>`` has both ``data()`` and
    // ``capacity()``.  A single CHARACTER sent to the array branch is then
    // recursed over as if it were 8 elements, consuming one format item per
    // *character*: ``READ (7,'(10A8)') CARD`` (NASTRAN's FFREAD control-card
    // read, reached from XREAD -> every control card of the deck) filled word
    // 1 and left words 2..10 blank, so the deck was unparseable and the job
    // died in XRCARD.  ``is_fstring`` is the trait the scalar STRING branch
    // dispatches on, so this predicate and that branch cannot disagree.
    template<typename X, typename = void>
    struct _has_capacity_member : std::false_type {};
    template<typename X>
    struct _has_capacity_member<X, std::void_t<decltype(
        std::declval<const X&>().capacity())>> : std::true_type {};

    // ``is_read_array`` requires BOTH a typed element ``data()`` pointer and
    // an element-count ``capacity()``.  ``fstrs_view`` (whose ``data()`` is a
    // raw byte buffer and whose ``capacity()`` is the single-element LEN, not
    // the element count) and ``fstrs_view::section`` (which has no
    // ``capacity()``) are excluded so they route through the ``_has_to_arr``
    // element-wise read path below.
    template<typename X>
    struct is_read_array
        : std::integral_constant<bool,
              f2c_has_data_ptr<std::decay_t<X>>::value
              && _has_capacity_member<std::decay_t<X>>::value
              && !is_fstring<std::decay_t<X>>::value
              && !is_fstring_dyn<std::decay_t<X>>::value
              && !is_scalar_ptr<std::decay_t<X>>::value
              && !is_common_ref<std::decay_t<X>>::value
              && !std::is_same_v<std::decay_t<X>, fstrs_view>> {};

    // Does the format text carry a DT edit descriptor?  A cheap pre-test so
    // the parse below runs only for the formats that can answer _dt_item();
    // every other format keeps the ordinary parse its own path performs (with
    // the BN/BZ/P scan that goes with it).
    bool _fmt_has_dt() const {
        if (!fmt) return false;
        if (__builtin_expect(_fmt_dt_cached >= 0, 1))
            return _fmt_dt_cached != 0;
        bool found = false;
        for (const char* q = fmt; *q; ++q) {
            char c0 = q[0];
            if (c0 == '\'' || c0 == '"') {          // quoted literal text
                char quote = c0;
                ++q;
                while (*q && *q != quote) ++q;
                if (!*q) break;
                continue;
            }
            if ((c0 | 0x20) != 'd') continue;
            if ((q[1] | 0x20) != 't') continue;
            // `DT` is the descriptor, not the `D` one followed by a literal
            // `T`: the next character must not continue a descriptor body.
            unsigned char n = static_cast<unsigned char>(q[2]);
            if (n == '\0' || n == ',' || n == ')' || n == '/' || n == ' ' ||
                n == '\'' || n == '"' || n == '(' || n == '_' ||
                ((n | 0x20u) >= 'a' && (n | 0x20u) <= 'z')) {
                found = true;
                break;
            }
        }
        _fmt_dt_cached = found ? 1 : 0;
        return found;
    }

    // Does the spec at the current item index say the item is transferred by
    // a DT edit descriptor?  Answered by the FORMAT alone, so it is checked
    // before anything about the unit: gfortran reports the descriptor/item
    // mismatch as the statement's first condition, even on a unit that is not
    // connected (measured: `read(10,fmt='(dt)',iostat=ios) i` is 5006 with
    // unit 10 closed).
    bool _dt_item() {
        if (__builtin_expect(_fmt_dt_cached == 0, 1)) return false;
        if (!fmt || is_unformatted) return false;
        if (!_fmt_has_dt()) return false;
        if (!specs_parsed) {
            // Only a DT-bearing format reaches here, so taking the parse now
            // (with the record breaks the ordinary path would have computed
            // in the same block) leaves that path nothing to redo.
            _parse_format_specs();
            _parse_record_breaks();
            specs_parsed = true;
        }
        if (item_index >= n_specs) return false;
        const std::string& sp = _r_specs()[item_index];
        return sp == "%dt";
    }
    // A DT item that no defined-I/O procedure can transfer: the error
    // condition of F2018 13.7.6 / 12.6.4.8, reported with the processor's own
    // message.  Measured on gfortran 15.2: IOSTAT 5006 and IOMSG =
    // "Missing DTIO procedure or intrinsic type passed for item 1 in
    // formatted transfer".
    void _dtio_reject() {
        dtio_error = true;
        read_error = true;
        iostat_ptr.assign(5006);
        iomsg_ptr.assign(
            "Missing DTIO procedure or intrinsic type passed for item 1 in "
            "formatted transfer");
    }

    template<typename Arr,
             std::enable_if_t<is_read_array<Arr>::value, int> = 0>
    read_builder& operator,(Arr& arr) {
        // The statement already met an error or the end of its input: F2018
        // 12.11 makes that end the data transfer, so no LATER item may
        // consume anything.  Without this the next item read the FOLLOWING
        // record, so one malformed value silently ate a record
        // (measured: gap_dg_read_bang's four reads of one scratch file).
        if (read_error || end_of_file || _rejected) return *this;
        if (_dt_item()) { _dtio_reject(); return *this; }
        if (!fp && !_src) {
            // Reading from an unopened unit: always treat as an error (not EOF)
            read_error = true;
            end_of_file = false;
            return *this;
        }
        if (_reject_rec_on_sequential()) return *this;
        using T = std::remove_pointer_t<decltype(std::declval<Arr&>().data())>;
        size_t n = static_cast<size_t>(arr.capacity());
        if (is_unformatted) {
            _unformatted_read_marker();
            _seek_to_record();
            // Zero-size array: Fortran treats a zero-sized array as an input
            // item with no effect — the READ succeeds (IOSTAT=0, no ERR=).
            // fread(ptr, size, 0) always returns 0, which would be misread
            // as "record does not exist" (_direct_record_oob).  Short-circuit
            // the request before calling fread.
            if (n == 0) return *this;
            // A SECTION's elements need not be adjacent: a strided section
            // (``bda(1:9:2)``) is a proxy whose ``data()`` is its FIRST
            // element and whose next element sits ``stride`` slots away.
            // Reading one contiguous run into ``data()`` therefore filled the
            // backing store sequentially and left every second element of the
            // section untouched (measured: gap_dg_direct_io_10's DIRECT
            // round-trip, whose three sections — two strided — came back
            // shifted).  The operand's own element accessor is the authority
            // on where element i lives, so a non-contiguous operand is read
            // element by element through it; a contiguous one keeps the
            // single bulk transfer.
            bool _contiguous = true;
            if constexpr (has_size_and_bracket<Arr>::value) {
                if constexpr (std::is_lvalue_reference_v<decltype(arr.flat_elem(0))>) {
                    if (n > 1)
                        _contiguous = static_cast<const void*>(&arr.flat_elem(1))
                                   == static_cast<const void*>(arr.data() + 1);
                } else if constexpr (is_f2c_array_v<std::decay_t<Arr>>) {
                    _contiguous = array_traits<std::decay_t<Arr>>::runtime_contiguous(arr);
                } else {
                    _contiguous = false;
                }
            }
            if (!_contiguous) {
                for (size_t _i = 0; _i < n; ++_i) {
                    (*this), arr.flat_elem(static_cast<int>(_i));
                }
                return *this;
            }
            size_t _want = sizeof(T) * n;
            size_t _got = 0;
            if constexpr (is_fstring_dyn<std::decay_t<T>>::value) {
                // Dynamic-length CHARACTER elements (e.g. fstring_dyn, which
                // owns a std::string) do not store their characters inline in
                // the array buffer: bulk-reading sizeof(T) * n bytes into
                // arr.data() overwrites the string objects themselves and
                // corrupts the heap.  Transfer each element's character
                // buffer via data()/capacity(), matching the scalar branch
                // below.
                _want = 0;
                for (size_t _i = 0; _i < n; ++_i) {
                    _want += arr.flat_elem(static_cast<int>(_i)).capacity();
                }
                if (_want == 0) return *this;
                for (size_t _i = 0; _i < n; ++_i) {
                    auto& _el = arr.flat_elem(static_cast<int>(_i));
                    const size_t _ew = _el.capacity();
                    size_t _one = _unf_seq_read(_el.data(), _ew);
                    _got += _one;
                    if (_one < _ew) break;
                }
            } else if constexpr (_is_arr_type<std::decay_t<Arr>>::value
                                 || is_f2c_array_v<std::decay_t<Arr>>) {
                // An OWNING (or whole-array contiguous view) operand: its
                // elements are one contiguous run, so the record transfers
                // in one read.
                _got = _unf_seq_read(arr.data(), _want);
            } else {
                // A SECTION-shaped operand (``a(1:9:2)``, a part reference):
                // it states its own element sequence through flat_elem, and
                // a stepped section's elements are NOT adjacent.  Reading the
                // record into data() therefore wrote the run CONTIGUOUSLY
                // from the section's first element — measured on
                // gap_dg_direct_io_10: `read(48,rec=3) bda(1:9:2), ...`
                // filled bda(1..5) with the two interleaved sections' values
                // instead of bda(1),bda(3),... The elements are transferred
                // in array element order (F2018 9.5.3.3), one at a time.
                if constexpr (std::is_lvalue_reference_v<decltype(arr.flat_elem(0))>) {
                    for (size_t _i = 0; _i < n; ++_i) {
                        size_t _one = _unf_seq_read(&arr.flat_elem((int)_i), sizeof(T));
                        _got += _one;
                        if (_one < sizeof(T)) break;
                    }
                } else {
                    for (size_t _i = 0; _i < n; ++_i) {
                        (*this), arr.flat_elem(static_cast<int>(_i));
                    }
                    return *this;
                }
            }
            if (_got == 0 && !_unf_short_record && !_unf_corrupt)
                _direct_record_oob();
            else if (_got < _want) _direct_record_short();
        } else {
            for (size_t _i = 0; _i < n; ++_i) {
                (*this), arr.flat_elem(_i);
            }
        }
        return *this;
    }

    // A READ item that is an ARRAY OPERAND through the runtime's
    // ``to_arr()`` hook but owns no storage of its own — a whole-array part
    // reference (``time%year``), a section view.  It is an array to Fortran
    // (F2018 9.7.2), so the item reads into its elements; the materialized
    // temporary is read and then written back through the reference's own
    // assignment, which walks the base.  Without this the operand fell to the
    // SCALAR item path and the READ transferred nothing (measured:
    // gap_dg_arrayio_12's ``read (cdate(:)(1:4),'(i4)') time%year``).
    // A READ item that the generated C++ renders as a PROXY PRVALUE — an
    // array section (``a(1:3)``, ``a(1:9:2)``) or a substring (``s(1:n)``) —
    // cannot bind to the lvalue item overloads below, so overload resolution
    // fell through to the BUILT-IN comma operator and the READ transferred
    // nothing (measured: ``read(10) str1(1:len)`` left the target blank, and
    // every array section in a READ list was dropped).  A proxy is a WRITABLE
    // HANDLE into the object it names, so binding the temporary is exact: the
    // writes go through to that array or string, which outlives the
    // statement.  Restricted to prvalues so the lvalue overloads keep owning
    // the ordinary case (and so neither template can be ambiguous with them).
    template<typename Arr, std::enable_if_t<
        is_read_array<Arr>::value && std::is_rvalue_reference_v<Arr&&>
        && !is_implied_do<std::decay_t<Arr>>::value, int> = 0>
    read_builder& operator,(Arr&& arr) { return (*this), arr; }

    template<typename T, std::enable_if_t<
        !is_read_array<T>::value && std::is_rvalue_reference_v<T&&>
        && !is_implied_do<std::decay_t<T>>::value, int> = 0>
    read_builder& operator,(T&& val) { return (*this), val; }
    // Scalar item.  Explicitly NOT for an array-shaped operand: the array
    // overload above deduces equally well for ``f2c::arr`` / ``farrs_view``,
    // so without this the two are ambiguous.  Both sides ask the SAME
    // predicate (``is_read_array``), so an operand can never satisfy both.
    template<typename T,
             std::enable_if_t<!is_read_array<T>::value, int> = 0>
    read_builder& operator,(T& val) {
        if (read_error || end_of_file || _rejected) return *this;
        if (_dt_item()) { _dtio_reject(); return *this; }
        if constexpr (_has_to_arr<std::decay_t<T>>::value) {
            // An ARRAY operand with no storage of its own — a whole-array
            // part reference (``time%year``), a section view.  It is an
            // array to Fortran (F2018 9.7.2), so the item reads into its
            // elements: the materialized temporary is read and then written
            // back through the reference's own assignment, which walks the
            // base.  Without this the operand fell to the scalar path and
            // the READ transferred nothing (measured: gap_dg_arrayio_12).
            auto _tmp = val.to_arr();
            (*this), _tmp;
            val = _tmp;
            return *this;
        }
        if (!fp && !_src) {
            // No file attached / no internal source: reading from an unopened unit.
            // gfortran: sequential → END= branch (end_of_file), direct → ERR= branch (read_error)
            // ifort:   always → ERR= branch (read_error)
#if defined(F2C_COMPILER_GFORTRAN)
            if (rec_num == 0) {
                end_of_file = true;
                read_error = false;
            } else {
                read_error = true;
                end_of_file = false;
            }
#else
            read_error = true;
            end_of_file = false;
#endif
            return *this;
        }
        if (_reject_rec_on_sequential()) return *this;
        // COMMON block members are f2c::common_ref<T>, a transparent
        // non-owning reference wrapper.  Unwrap to the underlying value
        // so the integral/floating/string branches below read into the
        // pointed-to storage (same pattern as the unformatted path).
        // static_cast<_VT&> invokes common_ref::operator T&(), yielding a
        // plain _VT&, so the recursive call terminates on the value type.
        if constexpr (is_common_ref<std::decay_t<T>>::value) {
            using _VT = typename std::decay_t<T>::value_type;
            if constexpr (common_ref<_VT>::uses_memcpy) {
                _VT _tmp = val._load();
                (*this), _tmp;
                val._store(_tmp);
                return *this;
            } else {
                return (*this), static_cast<_VT&>(val);
            }
        }
        // Scalar POINTER / ALLOCATABLE descriptors wrap a pointee and expose
        // ``data()`` only for ABI unwrapping; unwrap to ``*val`` so READ transfers
        // into the pointee instead of misdispatching to the array path.
        if constexpr (is_scalar_ptr<std::decay_t<T>>::value) {
            if (!val.ptr_) {
                read_error = true;
                iostat_ptr.assign(5001);
                return *this;
            }
            return (*this), *val.ptr_;
        }
        // A COMPLEX item under a FORMAT is transferred by TWO successive real
        // edit descriptors — real part, then imaginary part (F2018 13.7.5.2.3
        // with 12.6.4), each consuming one descriptor of the format and, when
        // it has only one, its own record through reversion.  The split must
        // precede the descriptor dispatch, which has no numeric arm for a
        // complex and would otherwise transfer NOTHING (measured:
        // gap_dg_read_float_3's `(2F6.2,2E10.3,2E11.4,2E8.1)` over four
        // COMPLEX items read eight zero components).  The list-directed path
        // is untouched: there a complex IS one item, taken as a (re,im) pair
        // by read_complex_pair below.
        if constexpr (std::is_same_v<std::decay_t<T>, f2c_c8> ||
                      std::is_same_v<std::decay_t<T>, f2c_c16>) {
            if (fmt && !is_unformatted) {
                (*this), val.r;
                (*this), val.i;
                return *this;
            }
        }
        if (is_unformatted) {
            _unformatted_read_marker();
            _seek_to_record();
            if constexpr (is_fstring<T>::value || is_fstring_dyn<T>::value) {
                // CHARACTER (any declared length): the unformatted record
                // holds LEN bytes of string buffer; read them into data()
                // (mirrors the WRITE side in write.h — sizeof(fstring_view)
                // is 16, not the string length).
                size_t _want = val.capacity();
                size_t _got = _unf_seq_read(val.data(), _want);
                if (_got == 0 && !_unf_short_record && !_unf_corrupt)
                    _direct_record_oob();
                else if (_got < _want) _direct_record_short();
            } else {
                size_t _got = _unf_seq_read(&val, sizeof(T));
                if (_got == 0 && !_unf_short_record && !_unf_corrupt)
                    _direct_record_oob();
                else if (_got < sizeof(T)) _direct_record_short();
            }
        } else if (fmt) {
            // Formatted read: parse format once, then use record-based approach
            // (one fgets line = one Fortran formatted record)
            if (!specs_parsed) {
                specs_parsed = true;
                // Reuse the memoized parse for this exact format text (the
                // read analog of the write-side format cache).  The parse is
                // a pure function of fmt, so a hit equals re-parsing.  On a
                // hit, alias the cache node's READ-ONLY spec vectors via
                // _cached_rfmt (no per-statement vector<string> deep copy);
                // only _spec_record_break is copied because consumption
                // clears its flags at reversion (must not disturb the shared
                // entry).
                if ((_cached_rfmt = read_fmt_cache_find(fmt)) != nullptr) {
                    _spec_record_break = _cached_rfmt->spec_record_break;
                    n_specs = _cached_rfmt->n_specs;
                    _reversion_start = _cached_rfmt->reversion_start;
                    _blank_mode = _cached_rfmt->blank_mode;
                    _scale_factor = _cached_rfmt->scale_factor;
                } else {
                // Pre-compute BN/BZ blank mode and P-scale factor from format string
                _blank_mode = 0;
                _scale_factor = 0;
                {
                    const char* fp = fmt;
                    while (*fp) {
                        if (*fp == '(' || *fp == ')' || *fp == ',' || *fp == ' ') { fp++; continue; }
                        if (*fp == '/') { fp++; break; } // would need new record
                        // Handle signed scale factor: +kP or -kP
                        int sign = 1;
                        if (*fp == '+' || *fp == '-') {
                            if (*fp == '-') sign = -1;
                            fp++;
                        }
                        int repeat = 0;
                        while (*fp >= '0' && *fp <= '9') { repeat = repeat * 10 + (*fp - '0'); fp++; }
                        if (repeat == 0) repeat = 1;
                        if (!*fp) break;
                        char c = *fp;
                        if (c == 'x' || c == 'X') {
                            fp++;
                        } else if (c == 'b' || c == 'B') {
                            fp++;
                            if (*fp == 'n' || *fp == 'N') { _blank_mode = 1; fp++; }
                            else if (*fp == 'z' || *fp == 'Z') { _blank_mode = 2; fp++; }
                        } else if (c == 'p' || c == 'P') {
                            _scale_factor = repeat * sign;
                            fp++;
                        } else if (c == 'h' || c == 'H') {
                            // Skip hollerith text
                            int hc = repeat;
                            fp++;
                            while (*fp && hc > 0) { fp++; hc--; }
                        } else if (c == '/' || c == ':' || c == '$') {
                            fp++;
                        } else if (c == '\'' || c == '"') {
                            // String literal in format
                            char q = c; fp++;
                            while (*fp && *fp != q) fp++;
                            if (*fp) fp++;
                        } else {
                            // Data specifier (I, F, E, D, A, L, Z, G)
                            break; // stop scanning — data specs handled per-item
                        }
                    }
                }
                // Build scanf format specs for data items
                _parse_format_specs();
                // Also parse record breaks from '/' in original Fortran format
                _parse_record_breaks();
                // Snapshot the pristine parse (pre-consumption) so later
                // READ statements with this format skip the parse entirely.
                ParsedReadFmt fresh;
                fresh.r_decimals = r_decimals;
                fresh.spec_widths = _spec_widths;
                fresh.r_specs = r_specs;
                fresh.spec_record_break = _spec_record_break;
                fresh.spec_x_skip = _spec_x_skip;
                fresh.spec_tab_col = _spec_tab_col;
                fresh.n_specs = n_specs;
                fresh.reversion_start = _reversion_start;
                fresh.blank_mode = _blank_mode;
                fresh.scale_factor = _scale_factor;
                read_fmt_cache_store(fmt, std::move(fresh));
                }
            }
            // A DT edit descriptor cannot be executed by the runtime — see
            // _dt_spec_error().  Detected BEFORE the record is loaded, so the
            // format error is the condition the statement reports even when
            // the connection has nothing to read (gfortran answers 5006, not
            // end-of-file, for `read(10,'(dt)') i` on a fresh unit).
            if (_dt_spec_error()) return *this;
            // Load a record on first call. Fortran reads ONE record
            // per READ statement; remaining items read from the same record
            // with padding (PAD='YES' default).
            if (item_index == 0 && _nonadv_active) {
                // NON-ADVANCING continuation: the statement resumes inside
                // the record the PREVIOUS statement left — same buffer, same
                // offset, and the format restarts at its first spec
                // (F2018 12.6.4.5).  Loading a fresh record here would
                // discard the rest of the line, which is what a
                // character-at-a-time reader depends on.
                _nonadv_active = false;
            } else if (item_index == 0 && !_adv_no && rec_num == 0 && !_src
                       && unit_num != 0 && !is_active_internal_unit(unit_num)
                       && _unit_info() && _unit_info()->nonadv_pending) {
                // Advancing formatted READ following a non-advancing READ
                // (F2018 12.6.4.5): resume from the unread tail of the
                // current record and clear nonadv_pending so this statement
                // finishes advancing past that record.
                UnitInfo* _na = _unit_info();
                _record_len = _na->nonadv_len;
                if (_record_len > (int)sizeof(_record_buf) - 1)
                    _record_len = (int)sizeof(_record_buf) - 1;
                if (_record_len > 0)
                    std::memcpy(_record_buf, _na->nonadv_buf, (size_t)_record_len);
                _record_buf[_record_len] = '\0';
                _record_offset = _na->nonadv_off;
                _record_ended_with_nl = true;
                _na->clear_nonadv_read_state();
            } else if (item_index == 0) {
                _record_buf[0] = '\0';
                _record_offset = 0;
                _record_len = 0;
                if (rec_num != 0) {
                    // Direct access: seek to record and read fixed recl bytes
                    _seek_to_record();
                    auto& _rd_info = units().get_info(unit_num);
                    int _rlen = _rd_info.recl > 0 ? _rd_info.recl : (int)sizeof(_record_buf) - 1;
                    if (_rlen > (int)sizeof(_record_buf) - 1) _rlen = sizeof(_record_buf) - 1;
                    size_t _got = fread(_record_buf, 1, _rlen, fp);
                    _record_buf[_got] = '\0';
                    // Strip trailing spaces (Fortran pads records with spaces)
                    while (_got > 0 && _record_buf[_got - 1] == ' ') _record_buf[--_got] = '\0';
                    _record_len = (int)_got;
                    if (_got == 0) {
                        end_of_file = feof(fp) != 0;
                        if (end_of_file) {
                            iostat_ptr.assign(iostat_end);
                        } else {
                            read_error = true;
                        }
                        return *this;
                    }
                    clearerr(fp);
                } else if (_src) {
                    _record_len = _read_sequential_record();
                    if (_record_len == 0 && end_of_file) {
                        // EOF: set end_of_file for was_eof() check
                        end_of_file = true;
                        iostat_ptr.assign(iostat_end);
                        return *this;
                    }
                } else {
                    _record_len = _read_sequential_record();
                    // An EMPTY record terminates with its newline: it is a record
            // of nothing, not end-of-file, even though the read-ahead has
            // already set feof() past that newline.
            if (_record_len == 0 && !_record_ended_with_nl
                    && (feof(fp) || end_of_file)) {
                        // EOF or error: set end_of_file for was_eof() check
                        end_of_file = true;
                        iostat_ptr.assign(iostat_end);
                        return *this;
                    }
                    if (ferror(fp)) {
                        // Non-EOF read error (e.g., reading from write-only file)
                        // Assign iostat immediately (not just in destructor) so
                        // that the caller's ios != 0 check works before ~read_builder.
                        read_error = true;
                        iostat_ptr.assign((rec_num != 0) ? 5001 : 5005);
                        return *this;
                    }
                    // Clear EOF: a successful record read should not falsely
                    // trigger feof() checks (which indicate PREVIOUS-read EOF)
                    clearerr(fp);
                }
                // Apply pre-computed X-skip offset
                _record_offset = 0;
            }
            // Format reversion: if all format specs consumed but more items
            // remain, read next record and resume at the start of the
            // innermost format group (Fortran reversion semantics), not the
            // format start.
            if (n_specs > 0 && item_index >= n_specs) {
                item_index = _reversion_start;
                _record_offset = 0;
                bool _next = _read_next_record();
                if (_next) {
                    _record_offset = 0;
                    // Reversion already advanced to a new record.  Suppress
                    // the '/' record break that marks the group start so it
                    // does not skip an extra record on the resumed pass.
                    if (item_index < (int)_spec_record_break.size())
                        _spec_record_break[item_index] = 0;
                } else {
#if defined(F2C_COMPILER_GFORTRAN)
                    // gfortran internal files: no more records → re-read from
                    // the existing buffer (padding with spaces). Set offset
                    // past end so all subsequent reads get full padding.
                    if (unit_num == 0) {
                        _record_offset = _record_len;
                        end_of_file = false;
                        if (fp) clearerr(fp);
                    } else
#endif
                    return *this;
                }
            }
            // Record break(s) from '/' in the Fortran format: advance the
            // stated number of records before processing this spec.  A
            // single spec can carry more than one break (consecutive record
            // terminators leave an empty record between them).
            if (item_index < n_specs) {
                for (int nb = (int)_spec_record_break[item_index]; nb > 0; --nb) {
                    _record_offset = 0;
                    if (!_read_next_record()) return *this;
                }
            }
            // Read the next value
            if (item_index < n_specs) {
                // Apply X-editing skip accumulated before this spec (1X, 3X,
                // TRn/TLn, ...) and then a Tn's ABSOLUTE column: Tn replaces
                // the position rather than advancing it (F2018 13.7.4).
                _record_offset += _r_xskip()[item_index];
                {
                    const auto& _tab = _r_tabcol();
                    if (item_index < (int)_tab.size() && _tab[item_index] >= 0)
                        _record_offset = _tab[item_index];
                }
                if (_record_offset < 0) _record_offset = 0;
                // NON-ADVANCING input past the end of its record: the item
                // cannot receive a value, and the condition is the
                // END-OF-RECORD one (F2018 12.6.4.5) — reported as -2, never
                // as an error, and never padded into a value the input does
                // not hold.
                if (_adv_no && _record_offset >= _record_len) {
                    _record_offset = _record_len;
                    _eor_cond = true;
                    iostat_ptr.assign(iostat_eor);
                    read_error = true;
                    return *this;
                }
                // BOZ edit descriptor on INPUT: the field is a bit string in
                // base 2, 8 or 16 and its VALUE is transferred to the item's
                // storage (F2018 13.7.2.4).  gfortran extends that to any
                // item type — a REAL receives the pattern, a CHARACTER
                // receives the character with that code — which is what the
                // reference's own round-trip test relies on.  The letter the
                // scanf translator emitted names the base.
                int boz_base = 0;
                {
                    const std::string& _sp = _r_specs()[item_index];
                    if (!_sp.empty()) {
                        switch (_sp.back()) {
                            case 'b': boz_base = 2;  break;
                            case 'o': boz_base = 8;  break;
                            case 'z': boz_base = 16; break;
                            default: break;
                        }
                    }
                }
                if (boz_base) {
                    int w = _r_widths()[item_index];
                    // Bw with no width (B0) is not a legal INPUT descriptor:
                    // gfortran reports a format error for it.
                    if (w <= 0) { read_error = true; return *this; }
                    int avail = std::max(0, _record_len - _record_offset);
                    int copy = std::min(w, avail);
                    // BN (the default) drops embedded blanks, BZ reads them
                    // as zeros — measured: `(b7)` over "1010 11" is 43, and
                    // `(bz,b7)` over the same field is 83.
                    unsigned long long uval = 0;
                    bool neg = false;
                    bool seen_digit = false;
                    for (int _i = 0; _i < w; _i++) {
                        char _c = (_i < copy) ? _record_buf[_record_offset + _i] : ' ';
                        if (_c == ' ') {
                            if (_blank_mode != 2) continue;   // BN: skip
                            _c = '0';
                        }
                        // A sign may precede the digits (measured: `(b2)` over
                        // "-1" is -1); it negates the bit string and is not a
                        // bit itself.
                        if (!seen_digit && (_c == '+' || _c == '-')) {
                            neg = (_c == '-');
                            continue;
                        }
                        int digit;
                        if (_c >= '0' && _c <= '9') digit = _c - '0';
                        else if (_c >= 'a' && _c <= 'f') digit = _c - 'a' + 10;
                        else if (_c >= 'A' && _c <= 'F') digit = _c - 'A' + 10;
                        else { read_error = true; break; }          // not a digit
                        if (digit >= boz_base) { read_error = true; break; }
                        uval = uval * (unsigned)boz_base + (unsigned long long)digit;
                        seen_digit = true;
                    }
                    // An all-blank field is the value 0 (measured), not an
                    // input error.
                    if (neg) uval = (unsigned long long)(-(long long)uval);
                    _record_offset += w;
                    if (read_error) return *this;
                    if constexpr (is_fstring<T>::value
                                  || is_fstring_dyn<T>::value) {
                        // CHARACTER item: the character with that code, then
                        // blanks to the end of the variable (measured: reading
                        // `(z2)` "67" into character(4) gives "g   ").
                        detail::raw_memset(val.data(), ' ', val.capacity());
                        if (val.capacity() > 0)
                            val.data()[0] = (char)(uval & 0xFFu);
                    } else if constexpr (std::is_floating_point_v<T>) {
                        // REAL item: the bit pattern.  Built byte by byte with
                        // the low-order byte first, so it does not depend on
                        // the host's endianness.
                        T tmp = static_cast<T>(0);
                        unsigned char* dst = reinterpret_cast<unsigned char*>(&tmp);
                        for (size_t _b = 0; _b < sizeof(T); ++_b)
                            dst[_b] = (unsigned char)((uval >> (8 * _b)) & 0xFFu);
                        val = tmp;
                    } else if constexpr (std::is_integral_v<T>) {
                        // INTEGER item: two's complement in the item's own
                        // width (`(b32)` all ones is -1, `(z10)` into an 8-byte
                        // integer keeps all ten hex digits).
                        val = static_cast<T>(uval);
                    } else {
                        read_error = true;
                    }
                    if (read_error) return *this;
                    item_index++;
                    return *this;
                }
                if constexpr (is_fstring<T>::value
                              || is_fstring_dyn<T>::value) {
                    // Bw/Ow/Zw on a CHARACTER: the field is a radix integer
                    // whose low byte is the character's first byte, which is
                    // how gfortran writes it (`character 'g' -> Z0 "67"`).
                    if (const int _rdx = _field_radix(item_index); _rdx != 10) {
                        int _w = _r_widths()[item_index];
                        if (_w <= 0) _w = (int)val.capacity();
                        int _avail = std::max(0, _record_len - _record_offset);
                        int _cp = std::min(_w, _avail);
                        std::string _fld((size_t)_cp, ' ');
                        if (_cp > 0)
                            std::memcpy(_fld.data(), _record_buf + _record_offset,
                                        (size_t)_cp);
                        std::string _digits;
                        for (char _ch : _fld)
                            if (_ch != ' ') _digits += _ch;
                        unsigned long long _uv = _digits.empty()
                            ? 0ull : std::strtoull(_digits.c_str(), nullptr, _rdx);
                        detail::raw_memset(val.data(), ' ', val.capacity());
                        if (val.capacity() > 0)
                            val.data()[0] = (char)(unsigned char)(_uv & 0xFFu);
                        _record_offset += _w;
                        return *this;
                    }
                    // A format: Fortran reads w characters from the record.
                    // If the record has fewer than w characters (and PAD='YES',
                    // which is the default), the field is padded with spaces to
                    // fill w characters. Then:
                    //   w <= len(variable): left-justify, pad remainder with spaces
                    //   w >  len(variable): take rightmost len(variable) chars
                    int w = _r_widths()[item_index];
                    int cap = (int)val.capacity();
                    if (w <= 0) w = cap;
                    int avail = std::max(0, _record_len - _record_offset);
                    // PAD='NO': fail if field width exceeds available data
                    if (unit_num != 0 && avail < w) {
                        auto& _info = units().get_info(unit_num);
                        std::string _pad = _info.pad;
                        for (auto& _c : _pad) _c = (char)toupper((unsigned char)_c);
                        if (_pad == "NO") {
                            _record_offset += w;
                            read_error = true;
                            return *this;
                        }
                        // Non-advancing input that runs past the record end
                        // meets the END-OF-RECORD condition (F2018 12.6.4.5):
                        // the field is still PAD='YES'-padded into the
                        // variable (the normal copy below does that), SIZE=
                        // counts only the characters the record held, and the
                        // statement reports -2 rather than an error.
                        if (_adv_no) {
                            _eor_cond = true;
                            iostat_ptr.assign(iostat_eor);
                        }
                    }
                    if (_adv_no && _eor_cond && _record_offset > _record_len)
                        _record_offset = _record_len;
                    // Build the w-char field (pad with spaces if record is short).
                    // w is a RUNTIME value from the format spec (e.g. FORMAT(1024A)
                    // in arpack-ng's mmio.f), so the field buffer is sized by w —
                    // a fixed literal would be overrun by any larger width.
                    int copy_len = std::min(w, avail);
                    std::string _field((size_t)std::max(w, 1), ' ');
                    std::memcpy(_field.data(), _record_buf + _record_offset, (size_t)copy_len);
                    // Apply A-format rules
                    detail::raw_memset(val.data(), ' ', cap);
                    if (w <= cap) {
                        detail::raw_memcpy(val.data(), _field.data(), (size_t)w);
                    } else {
                        // ifort: always rightmost cap chars.
                        // gfortran: if field was padded (copy_len < w) → leftmost;
                        //           if not padded → rightmost (Fortran standard).
#if defined(F2C_COMPILER_GFORTRAN) && !defined(F2C_COMPILER_IFORT)
                        if (copy_len < w)
                            detail::raw_memcpy(val.data(), _field.data(), (size_t)cap);
                        else
                            detail::raw_memcpy(val.data(), _field.data() + (w - cap), (size_t)cap);
#else
                        detail::raw_memcpy(val.data(), _field.data() + (w - cap), (size_t)cap);
#endif
                    }
                    _record_offset += w;
                } else {
                    // Determine if this format spec is A (character) format.
                    // Check r_specs[item_index]: if it ends in 'c' or 's', it's A format.
                    bool is_a_format = false;
                    {
                        const std::string& sp = _r_specs()[item_index];
                        if (!sp.empty()) {
                            char last = sp.back();
                            is_a_format = (last == 'c' || last == 's');
                        }
                    }
                    // An Lw spec also ends in 'c' ("%<w>lc") but is NOT A
                    // format — the target's own type decides, and the A path
                    // would copy the field's raw bytes into the logical.
                    constexpr bool is_logical = is_f2c_logical<T>::value;
                    if (is_logical) is_a_format = false;
                    int w = _r_widths()[item_index];
                    // A format default width (no width = read up to variable
                    // size); Lw without a width can only be one character.
                    if (w <= 0) w = is_logical ? 1 : (is_a_format ? 32 : 12);
                    // avail derives from the tracked record length (_record_len),
                    // which counts NUL bytes — no strlen fallback needed.
                    int avail = std::max(0, _record_len - _record_offset);
                    // PAD='NO': fail if field width exceeds available data
                    if (unit_num != 0 && avail < w) {
                        auto& _info = units().get_info(unit_num);
                        std::string _pad = _info.pad;
                        for (auto& _c : _pad) _c = (char)toupper((unsigned char)_c);
                        if (_pad == "NO") {
                            _record_offset += w;
                            read_error = true;
                            return *this;
                        }
                    }
                    int copy = std::min(w, avail);
                    char field[128];
                    if (w > 0 && w < (int)sizeof(field)) {
                        std::memcpy(field, _record_buf + _record_offset, copy);
                        std::memset(field + copy, ' ', w - copy);
                        field[w] = '\0';
                    } else {
                        field[0] = '\0';
                    }
                    int n = 0;
                    if constexpr (is_f2c_logical<T>::value) {
                        // Lw edit descriptor.  The field is `w` characters and
                        // the value is its first non-blank character: T/t →
                        // .TRUE. (-1), F/f → .FALSE. (0).  Leading blanks are
                        // legal and the '.' in the .TRUE./.FALSE. spellings is
                        // skipped.  A blank field (an exhausted record, or
                        // PAD='YES' past the end) is .FALSE., not an error.
                        //
                        // This branch is what the BLAS testers depend on:
                        // `READ(NIN,FMT=9984)SNAMET,LTESTT` (9984 = (A10,L2))
                        // carries the per-routine test flag in columns 11-12,
                        // and leaving it untouched marked every routine
                        // "WAS NOT TESTED".
                        bool _t = false;
                        for (int _i = 0; _i < w; _i++) {
                            char _c = field[_i];
                            if (_c == ' ' || _c == '.') continue;
                            _t = (_c == 'T' || _c == 't');
                            break;
                        }
                        val = static_cast<T>(_t ? F2C_LOGICAL_TRUE_4 : 0);
                        n = 1;
                        _record_offset += w;
                    } else if constexpr (std::is_integral_v<T>) {
                        if (is_a_format) {
                            // Fortran A format into integer: copy raw bytes
                            // directly into the variable (Hollerith semantics).
                            // When w > 0: copy w bytes (explicit width), capped at sizeof(T)
                            // When w == 0: copy up to sizeof(T) bytes (no width specified)
                            int _cpy_sz = w > 0 ? std::min(w, (int)sizeof(T)) : (int)sizeof(T);
                            // Record length is tracked exactly at read time
                            // (_record_len), so NUL bytes in binary A4 data are
                            // counted and a short record yields a short avail —
                            // the field is then padded with spaces (PAD='YES').
                            int _rec_avail = std::max(0, _record_len - _record_offset);
                            _cpy_sz = std::min(_cpy_sz, _rec_avail);
                            // When w > sizeof(T), Fortran A format right-justifies:
                            // take the rightmost sizeof(T) bytes from the field.
                            // Only apply when the full field width is available.
                            int _a_src_off = _record_offset;
                            if (w > (int)sizeof(T) && _rec_avail >= w) {
                                _a_src_off += w - (int)sizeof(T);
                            }
                            if (_cpy_sz > 0)
                                detail::raw_memcpy(&val, _record_buf + _a_src_off, _cpy_sz);
                            if (_cpy_sz < (int)sizeof(T))
                                detail::raw_memset((char*)&val + _cpy_sz, ' ', sizeof(T) - _cpy_sz);
                            n = 1;
                            _record_offset += (w > 0 ? w : _cpy_sz);
                        } else {
                            // Apply BN/BZ processing: strip blanks (BN/default)
                            // or replace blanks with '0' (BZ) before parsing integer
                            char processed[128];
                            int pi = 0;
                            for (int fi = 0; field[fi] && pi < (int)sizeof(processed) - 1; fi++) {
                                if (field[fi] == ' ') {
                                    if (_blank_mode == 2) processed[pi++] = '0'; // BZ
                                    // BN or default: skip blank
                                } else {
                                    processed[pi++] = field[fi];
                                }
                            }
                            processed[pi] = '\0';
                            // Bw/Ow/Zw carry their RADIX as the spec's last
                            // character (see fortran_format_to_scanf); every
                            // other integer descriptor is decimal.
                            int _radix = 10;
                            {
                                const std::string& _sp = _r_specs()[item_index];
                                if (!_sp.empty()) {
                                    switch (_sp.back()) {
                                        case 'b': _radix = 2; break;
                                        case 'o': _radix = 8; break;
                                        case 'z': _radix = 16; break;
                                        default: break;
                                    }
                                }
                            }
                            char* end = nullptr;
                            long v = std::strtol(processed, &end, _radix);
                            bool complete = (end != processed);
                            if (complete) {
                                for (const char* p = end; *p; p++) {
                                    if (*p != ' ') { complete = false; break; }
                                }
                            }
                            if (complete) {
                                val = static_cast<T>(v);
                                n = 1;
                                _record_offset += w;
                            } else if (processed[0] == '\0') {
                                // Fortran standard: with blank nullification
                                // (BN, the default for formatted input), an
                                // all-blank numeric field reads as zero — not
                                // an input error (gfortran/ifort: iostat=0,
                                // internal and external files alike).
                                val = static_cast<T>(0);
                                n = 1;
                                _record_offset += w;
                            } else {
                                _record_offset += w;
                                if (item_index == 0) read_error = true;
                            }
                        }
                    } else if constexpr (std::is_floating_point_v<T>) {
                    // Bw/Ow/Zw on a REAL: the field is the item's bit
                    // pattern, which gfortran (an extension) stores back into
                    // it unchanged (measured: real(4) written with Z0 and read
                    // with Z32 round-trips).
                    if (const int _rdx = _field_radix(item_index); _rdx != 10) {
                        char _proc[128];
                        int _pi = 0;
                        for (int _fi = 0; field[_fi] && _pi < (int)sizeof(_proc) - 1; _fi++)
                            if (field[_fi] != ' ') _proc[_pi++] = field[_fi];
                        _proc[_pi] = '\0';
                        unsigned long long _uv = std::strtoull(_proc, nullptr, _rdx);
                        // The integer's VALUE is the item's bit pattern with
                        // the field's leftmost digit as the item's most
                        // significant bit, so the bytes go in from the low
                        // address upward (little-endian storage).
                        for (size_t _bi = 0; _bi < sizeof(T); ++_bi) {
                            ((unsigned char*)&val)[_bi] = (unsigned char)(_uv & 0xFFu);
                            _uv >>= 8;
                        }
                        n = 1;
                        _record_offset += w;
                    } else if (is_a_format) {
                        // Fortran A format into floating point: copy raw bytes
                        // directly into the variable (Hollerith semantics).
                        // When the record contains raw binary bytes (from a
                        // previous write with A format), strtod can't parse them.
                        // Copy w bytes into the first (lowest address) bytes of
                        // the value, then pad remaining bytes with spaces.
                        // Do NOT narrow to float - match ifort behavior exactly.
                        int _cpy_sz = w > 0 ? std::min(w, (int)sizeof(T)) : (int)sizeof(T);
                        // Record length is tracked exactly at read time
                        // (_record_len), so NUL bytes in binary A4 data are
                        // counted and a short record yields a short avail —
                        // the field is then padded with spaces (PAD='YES').
                        int _rec_avail = std::max(0, _record_len - _record_offset);
                        _cpy_sz = std::min(_cpy_sz, _rec_avail);
                        // When w > sizeof(T), Fortran A format right-justifies:
                        // take the rightmost sizeof(T) bytes from the field.
                        // Only apply when the full field width is available.
                        int _a_src_off = _record_offset;
                        if (w > (int)sizeof(T) && _rec_avail >= w) {
                            _a_src_off += w - (int)sizeof(T);
                        }
                        if (_cpy_sz > 0)
                            detail::raw_memcpy(&val, _record_buf + _a_src_off, _cpy_sz);
                        if (_cpy_sz < (int)sizeof(T))
                            detail::raw_memset((char*)&val + _cpy_sz, ' ', sizeof(T) - _cpy_sz);
                        n = 1;
                        _record_offset += (w > 0 ? w : _cpy_sz);
                        } else {
                        // Apply BN/BZ processing: BN skips blanks, BZ replaces with '0'
                        char processed[256];
                        int pi = 0;
                        for (int fi = 0; field[fi] && pi < (int)sizeof(processed) - 2; fi++) {
                            if (field[fi] == ' ') {
                                if (_blank_mode == 2) processed[pi++] = '0'; // BZ
                                // BN or default: skip blank
                            } else {
                                processed[pi++] = field[fi];
                            }
                        }
                        processed[pi] = '\0';
                        // Check for explicit decimal point and exponent
                        bool has_decimal = false, has_exponent = false;
                        for (int i = 0; processed[i]; i++) {
                            if (processed[i] == '.') has_decimal = true;
                            if (processed[i] == 'e' || processed[i] == 'E' ||
                                processed[i] == 'd' || processed[i] == 'D')
                                has_exponent = true;
                        }
                        // Fortran D edit descriptor: the exponent marker may be
                        // 'D'/'d' (e.g. D26.17 writes 0.10000000000000001D+01),
                        // which strtod does not accept. Normalize D/d exponents
                        // to E so the field parses like gfortran/ifort.
                        for (int i = 0; processed[i]; i++)
                            if (processed[i] == 'd' || processed[i] == 'D')
                                processed[i] = 'E';
                        // Fortran F/E input editing also accepts a trailing
                        // sign exponent without an exponent letter — the
                        // signed integer after the mantissa IS the exponent
                        // ('2.5+1' == 2.5e1, '3.0-2' == 3.0e-2). strtod does
                        // not accept that form, so insert the exponent letter
                        // when no E/D marker is present: '2.5+1' → '2.5E+1'.
                        // A sign at field[0] is the value's own sign, not an
                        // exponent. Mark has_exponent so a P-scale factor is
                        // not applied to a field that does carry an exponent.
                        if (!has_exponent) {
                            for (int i = 1; processed[i]; i++) {
                                if ((processed[i] == '+' || processed[i] == '-') &&
                                    (processed[i - 1] == '.' ||
                                     (processed[i - 1] >= '0' && processed[i - 1] <= '9'))) {
                                    int plen = (int)std::strlen(processed);
                                    for (int j = plen + 1; j > i; j--)
                                        processed[j] = processed[j - 1];
                                    processed[i] = 'E';
                                    has_exponent = true;
                                    break;
                                }
                            }
                        }
                        char* end = nullptr;
                        double v = std::strtod(processed, &end);
                        bool complete = true;
                        if (end == processed) {
                            complete = false;
                        } else {
                            for (const char* p = end; *p; p++) {
                                if (*p != ' ') { complete = false; break; }
                            }
                        }
                        if (complete) {
                            val = static_cast<T>(v);
                            n = 1;
                            _record_offset += w;
                            // Apply d-scaling only if no explicit decimal point
                            if (!has_decimal && _r_decimals()[item_index] > 0) {
                                double dval = static_cast<double>(val);
                                double scale = 1.0;
                                for (int _i = 0; _i < _r_decimals()[item_index]; _i++)
                                    scale *= 10.0;
                                val = static_cast<T>(dval / scale);
                            }
                            // Apply P-scale factor only if no explicit exponent in input
                            if (!has_exponent && _scale_factor != 0) {
                                double dval = static_cast<double>(val);
                                double ps = 1.0;
                                int k = _scale_factor;
                                if (k > 0) {
                                    for (int _i = 0; _i < k; _i++) ps *= 10.0;
                                    val = static_cast<T>(dval / ps);  // kP: value * 10^(-k)
                                } else {
                                    for (int _i = 0; _i < -k; _i++) ps *= 10.0;
                                    val = static_cast<T>(dval * ps);  // negative kP: value * 10^(|k|)
                                }
                            }
                        } else if (processed[0] == '\0') {
                            // Fortran standard: with blank nullification
                            // (BN, the default for formatted input), an
                            // all-blank numeric field reads as zero — not
                            // an input error (gfortran/ifort: iostat=0,
                            // internal and external files alike).
                            val = static_cast<T>(0);
                            n = 1;
                            _record_offset += w;
                        } else {
                            _record_offset += w;
                            if (item_index == 0) read_error = true;
                        }
                    }
                    }
                    if (n < 1 && item_index > 0) {
                        // Zero on subsequent specs (Fortran record exhaustion).
                        // The failing branch above already advanced the field
                        // width (_record_offset += w) — a formatted data edit
                        // descriptor consumes exactly w characters regardless
                        // of parse success, so do not advance again here.
                        if constexpr (std::is_integral_v<T>)
                            val = 0;
                        else if constexpr (std::is_floating_point_v<T>)
                            val = 0;
                    }
                }
                ++item_index;
            }
        } else {
            // List-directed read.  A single token is read and then parsed
            // here rather than with `fscanf("%lf")` because Fortran's
            // numeric input syntax is wider than C's: `D`/`d` exponents
            // (every LAPACK `.in` file) and the exponent letter omitted
            // (`2.5+1`).  `fscanf` not only mis-parses those, it consumes
            // NOTHING on a failed conversion — so a driver loop reading
            // until its `0` sentinel spins forever.  See
            // fortran_number_to_c above.
            int n = 0;
            ++_list_item_no;   // the ordinal the IOMSG= text names
            // Publish the rule for the tokenizer: the separator the ACTIVE
            // DECIMAL= does not allow (see list_foreign_separator).  It stays
            // set past this item because the rule holds for the whole
            // statement, and is restored by ~read_builder.
            if (unit_num != 0) {
                try {
                    const std::string& _ds = units().get_info(unit_num).decimal;
                    if (!_ds.empty()) _set_decimal(_ds.c_str(), false);
                } catch (...) {}
            }
            list_decimal_comma() = (_decimal_comma != 0);
            list_stream ls = _make_list_stream();
            bool got_token = false;      // a token was read but not parsed
            // A NULL value was read (``c,,c`` or ``r*``).  It leaves its
            // item unchanged, which is a SUCCESSFUL read — without this the
            // "a token arrived but would not convert" test below saw the
            // consumed separator and set read_error.
            bool got_null = false;
            if constexpr (is_fstring<T>::value
                          || is_fstring_dyn<T>::value) {
                // NOTE: the target is blanked only once a value has actually
                // been obtained (below).  A NULL value — `c,,c`, a separator
                // in the value position — leaves its item UNCHANGED
                // (F2018 13.10.3.2), so blanking here first destroyed the
                // value the statement was supposed to preserve (measured:
                // gap_dg_pr121234's `read("  ;;33 ,44 ",*,decimal='comma') a`
                // must leave `a` as it was).
                // A delimited character value: F2018 13.10.3.2 — in
                // list-directed input a character value may be written as
                // `'abc'` or `"abc"`, and the delimiters are NOT part of the
                // value.  `fscanf("%s")` kept them, so `READ(nin,*) SUMMRY`
                // turned the `.in` line `'cblat2.out'` into the FILE NAME
                // `'cblat2.out'` (quotes included), and the BLAS testers
                // wrote their summary to that literal name instead of the
                // path ctest looks for — 8 tests failed on a missing file.
                //
                // Read the token, then strip ONE matching delimiter pair.
                // Only a pair counts: a lone quote at either end is data
                // (`the '90s` must survive), and the check that both ends
                // carry the SAME character is what distinguishes a delimited
                // value from a value that merely starts or ends with a quote.
                char tok[512];
                if (next_list_value(ls, _list_rep, tok, sizeof(tok),
                                    got_null) && !got_null && tok[0]) {
                    // Under DECIMAL='COMMA' the comma is the DECIMAL POINT,
                    // so it is neither a separator nor data in a CHARACTER
                    // value: libgfortran reports it and leaves the item
                    // alone (measured on gfortran 15.2: a list-directed read
                    // of "33,44" into CHARACTER with DECIMAL='comma' is
                    // 5010 and the variable keeps its old value).
                    if (list_decimal_comma() && std::strchr(tok, ',')) {
                        got_token = true;
                        iomsg_ptr.assign(
                            "Comma not allowed as separator with DECIMAL='comma'");
                    } else {
                    detail::raw_memset(val.data(), ' ', val.capacity());
                    const char* src = tok;
                    size_t len = std::strlen(tok);
                    // The tokenizer already keeps a quoted value whole (see
                    // read_list_token), so only the delimiters are stripped.
                    if (len >= 2 && (tok[0] == '\'' || tok[0] == '"')
                            && tok[len - 1] == tok[0]) {
                        tok[len - 1] = '\0';
                        src = tok + 1;
                    }
                    // The target is blank-padded above; copy the value and
                    // leave the remaining blanks (Fortran blank-pads a
                    // CHARACTER result that is shorter than the variable).
                    detail::raw_memcpy(val.data(), src,
                                       std::min(std::strlen(src), val.capacity()));
                    n = 1;
                    }
                }
            } else if constexpr (is_f2c_logical<T>::value) {
                // List-directed LOGICAL: the token is T/t/F/f, or the
                // .TRUE./.FALSE. spellings.  Only the first non-blank,
                // non-'.' character decides, exactly as in the Lw edit
                // descriptor above.  Without this branch the token fell to
                // the bare `fscanf("%s")` at the end of this chain and its raw
                // bytes were written straight into the logical object.
                char tok[256];
                if (next_list_value(ls, _list_rep, tok, sizeof(tok),
                                    got_null) && !got_null && tok[0]) {
                    const char* q = tok;
                    while (*q == ' ' || *q == '.') ++q;
                    // A logical input value is T/F (optionally dotted, and
                    // optionally followed by the rest of the word).  Any
                    // OTHER token is an input error — the old rule accepted
                    // every token as .FALSE., so a malformed record read
                    // "successfully" and took no ERR= branch (measured:
                    // `READ(10,*,ERR=80) ltype` on "dddd dddd" succeeded).
                    const char _c = (char)toupper((unsigned char)*q);
                    if (_c == 'T' || _c == 'F') {
                        val = static_cast<T>(_c == 'T' ? F2C_LOGICAL_TRUE_4 : 0);
                        n = 1;
                    } else {
                        got_token = true;
                        // A token that BEGINS with a digit was taken as a
                        // repeat count first (libgfortran's parse_repeat runs
                        // before the logical body): `3.4` is the digits "3"
                        // followed by something that is not '*', which is the
                        // Bad-repeat-count condition, not a bad logical.
                        _list_bad((tok[0] >= '0' && tok[0] <= '9')
                                  ? LIE_REPEAT : LIE_LOGICAL);
                    }
                }
            } else if constexpr (std::is_integral_v<T>) {
                // EVERY integer kind reads as a decimal TOKEN: the Fortran
                // value is a number, and the storage width is a property of
                // the declaration, not of how the item is read.  Listing the
                // kinds was a second, narrower statement of "this is an
                // integer" and it missed INTEGER*1 / INTEGER*2, which fell to
                // the byte-wise ``fscanf("%s")`` below — that wrote the
                // token's CHARACTERS into the two-byte object, so
                // gap_dg_unit_1's ``read(lun,*) anum`` over an INTEGER(KIND=2)
                // turned the written 5 into 53 (the bytes '5' and '\0').
                // The WRITE side carries dedicated small-kind branches; the
                // read side needs none, because strtoll already answers the
                // value for any width.
                char tok[256];
                if (next_list_value(ls, _list_rep, tok, sizeof(tok),
                                    got_null) && !got_null && tok[0]) {
                    if (!normalize_decimal_point(tok)) {
                        got_token = true;
                        _list_bad(LIE_INTEGER);
                    } else {
                    char* stop = nullptr;
                    long long iv = std::strtoll(tok, &stop, 10);
                    // A REAL-looking token assigned to an INTEGER is a
                    // conversion error, not a silent truncation.
                    if (stop != tok && *stop == '\0') { val = (T)iv; n = 1; }
                    else { got_token = true; _list_bad(LIE_INTEGER); }
                    }
                }
            } else if constexpr (std::is_same_v<T, f2c_r4>
                                 || std::is_same_v<T, float>
                                 || std::is_same_v<T, f2c_r8>
                                 || std::is_same_v<T, double>) {
                char tok[256];
                double dv = 0.0;
                if (next_list_value(ls, _list_rep, tok, sizeof(tok),
                                    got_null) && !got_null && tok[0]) {
                    if (normalize_decimal_point(tok)
                            && parse_fortran_number(tok, dv)) { val = (T)dv; n = 1; }
                    else { got_token = true; _list_bad(LIE_REAL); }
                }
            } else if constexpr (std::is_same_v<T, f2c_c8>
                                 || std::is_same_v<T, f2c_c16>) {
                // A COMPLEX element is a real part, a comma and an imaginary
                // part — up to three tokens, whichever way the input chose to
                // space them.  Falling through to the `fscanf("%s")` branch
                // below took ONE token per element and wrote its bytes into
                // the complex object, which both produced garbage values and
                // left the stream short of the record boundary.
                double cr = 0.0, ci = 0.0;
                int r = read_complex_pair(ls, cr, ci, _list_rep);
                if (r > 0) { val = T((decltype(val.r))cr, (decltype(val.r))ci); n = 1; }
                else if (r < 0) { got_token = true; _list_bad(LIE_COMPLEX); }
            } else
                n = fscanf(fp, "%s", reinterpret_cast<char*>(&val));
            if (n >= 1 || got_null) _list_item_ok = true;
            if (n >= 1) ls.clear_err();
            // A token that arrived but would not convert is an error on its
            // own account — the `!feof` test below must not excuse it.  It
            // would: reading the token consumed it, so a malformed LAST
            // token in the record leaves the stream at EOF, which is exactly
            // the state this test reads as "nothing further to read" rather
            // than "this field failed" (`read(str,*,err=) val1, val2` with
            // the record "20. *" took the success branch).  The `!feof`
            // form remains right for the `fscanf` branches above, where a
            // failed conversion consumes nothing and so cannot reach EOF.
            else if (got_token || (!got_null && !ls.eof())) read_error = true;
            // Nothing was available because the input is exhausted: that is
            // end-of-file, and `READ(u,*,END=n)` must be able to see it.
            // The formatted paths set `end_of_file` themselves (via
            // `_read_sequential_record`'s callers); this branch read tokens
            // directly, so nothing had set it and `was_eof()` stayed false
            // forever.  A driver looping `READ(...,END=)` on a `0` sentinel
            // therefore never left the loop — `cdrvsx` spun until its `I3`
            // counter overflowed.
            else if (n == 0 && !got_token) {
                if (ls.eof()) {
                    end_of_file = true;
                    iostat_ptr.assign(iostat_end);
                } else if (ls.err()) {
                    read_error = true;
                    iostat_ptr.assign((rec_num != 0) ? 5001 : 5005);
                }
            }
        }
        return *this;
    }

    template<typename Func, typename R>
    read_builder& operator,(const implied_do<Func, R>& ido) {
        ido.for_each([this](auto&& val) {
            (*this), val;
        });
        return *this;
    }

    ~read_builder() {
        _finish_nonadv();
        _finish_body();
        if (_fmem_buf) { delete[] _fmem_buf; _fmem_buf = nullptr; }
    }

    void _finish_body() {
        if (_finished) return;
        _finished = true;
        // The tokenizer's DECIMAL= rule belongs to this statement (see
        // list_decimal_comma); nothing outside it may inherit it.
        list_decimal_comma() = false;
        if (_src && !fp) {
            // Internal-source mode: no FILE* record-boundary fixup.  The
            // iostat decision mirrors the gfortran internal-file path below:
            // a format/field failure is a positive code, EOF after successful
            // reads is NOT an error (records pad with spaces, PAD='YES'),
            // and a clean read is 0.
            if (direct_record_error != DIRECT_READ_OK) {
#ifdef F2C_COMPILER_IFORT
                iostat_ptr.assign(36);
#else
                iostat_ptr.assign(direct_record_error == DIRECT_READ_OOB ? 5002 : 5016);
#endif
            } else if (dtio_error) {
                // The DT item condition, with the code and message
                // _dtio_reject already assigned.
            } else if (read_error) {
                iostat_ptr.assign((rec_num != 0) ? 5001 : 5005);
            } else if (end_of_file) {
                // Internal buffer exhausted.  A FORMATTED internal read pads
                // a short record with spaces (PAD='YES'), so running out is
                // not an error there; a LIST-DIRECTED one has no fields to
                // pad — the value list simply has no more values, which is
                // the end-of-file condition (measured: reading four reals
                // from ' 1.0 1.0 1.0' answers -1 under gfortran).
#if defined(F2C_COMPILER_GFORTRAN)
                if (!read_error && fmt) iostat_ptr.assign(0);
                else iostat_ptr.assign(iostat_end);
#else
                iostat_ptr.assign(iostat_end);
#endif
            } else {
                iostat_ptr.assign(0);
            }
            return;
        }
        if (fp) {
            // Capture EOF state BEFORE any fgetc/clearerr calls in the
            // destructor (those destroy the EOF flag).
            bool was_eof = _list_pread_active() ? false : (feof(fp) != 0);
            // Any advancing READ (including dataless formatted or
            // list-directed) consumes and clears a pending non-advancing
            // record left by an earlier ADVANCE='NO' READ.
            if (!_adv_no && unit_num != 0 && !is_active_internal_unit(unit_num)) {
                if (UnitInfo* _na = _unit_info()) {
                    if (__builtin_expect(_na->nonadv_pending, 0)) {
                        if (fmt && read_fmt_detail::fmt_is_dataless(fmt))
                            _record_ended_with_nl = true;
                        _na->clear_nonadv_read_state();
                    }
                }
            }
            if (rec_num != 0) {
                // Direct access: position past record boundary
                auto& _rd_info = units().get_info(unit_num);
                if (_rd_info.recl > 0 && fp)
                    fseeko(fp, (off_t)rec_num * _rd_info.recl, SEEK_SET);
                clearerr(fp);
            } else if (fmt && !_record_consumed) {
                // Adopted Fortran-runtime stream: the pread record path
                // (_read_sequential_record) already advanced past the record
                // including its newline, so no record-boundary fixup is needed
                // here.  The look-ahead below would corrupt the shared offset
                // anyway: libc fseeko on the unbuffered adopted stream uses a
                // stale SEEK_CUR base and mis-rewinds (observed lseek to the
                // record start instead of -1 — gap_mixed_io_rewind).
                // Do NOT return early: fall through so IOSTAT=/IOMSG=/EOF/error
                // handling and the tail sync to the Fortran runtime all run.
                if (!_info && unit_num != 0 && units().is_adopted_unit(unit_num)) {
                    clearerr(fp);
                    // pread never updates stdio's EOF flag; end_of_file is the
                    // authoritative EOF signal for adopted streams.
                    was_eof = false;
                } else if (read_fmt_detail::fmt_is_dataless(fmt)) {
                    // For empty-format READ (just advance record), consume until
                    // newline — but ONLY when the record read stopped short of
                    // it.  ``_consume_record`` already read the record through
                    // its newline, and consuming to the NEXT one swallowed a
                    // whole record per such READ (measured: gap_dg_read_x_eof
                    // lost its third record).
                    if (!_record_ended_with_nl) {
                        int c;
                        do { c = fgetc(fp); } while (c != '\n' && c != EOF);
                        clearerr(fp);
                    }
                } else if (!_adv_no && unit_num != 0 && !is_active_internal_unit(unit_num)
                           && _unit_info() && _unit_info()->dtio_child_depth > 0) {
                    // Child formatted READ inside defined derived-type input
                    // (F2018 12.6.4.8.3): do not discard the rest of the
                    // current record so the next child transfer (formatted or
                    // list-directed) continues from the exact position left by
                    // this statement.
                    long _unread = (long)(_record_len - _record_offset)
                                   + (_record_ended_with_nl ? 1L : 0L);
                    if (_unread > 0 && _record_offset >= 0 && _record_offset <= _record_len) {
                        clearerr(fp);
                        fseeko(fp, -_unread, SEEK_CUR);
                    }
                } else {
                    // The record-boundary probe below exists ONLY for
                    // records whose read stopped mid-record (longer than
                    // _record_buf) or at EOF: those reads did NOT consume
                    // the record's '\n', so one character must be probed to
                    // tell "record ends here" ('\n' → consume it) from
                    // "record continues" (data → rewind).  When the last
                    // record read ended at its own newline
                    // (_record_ended_with_nl), the position is ALREADY past
                    // the record boundary — probing here reads the FIRST
                    // character of the NEXT record.  For a blank next
                    // record that probe consumes the whole blank record
                    // (its '\n'), and a following BACKSPACE then rewinds
                    // to the wrong record (gap_read_lookahead_blank_line).
                    // The rewind must restore the UNDERLYING kernel offset,
                    // not just stdio's pushback: unit_manager's shared-fd
                    // adopt path (dup + fdopen + setbuf(NULL)) has no stdio
                    // buffer, so ungetc() leaves the shared file offset
                    // advanced and desyncs a Fortran runtime that continues
                    // reading the same descriptor.
                    if (!_record_ended_with_nl) {
                        int c = fgetc(fp);
                        if (c == EOF) {
                            clearerr(fp);
                        } else if (c != '\n') {
                            if (fseeko(fp, -1, SEEK_CUR) != 0)
                                ungetc(c, fp);
                        }
                    }
                }
            } else if (!is_unformatted && !_record_consumed) {
                // List-directed (fmt == nullptr, formatted only).  An
                // UNFORMATTED read also has fmt == nullptr, and its bytes are
                // binary record data — eating them here corrupts the stream
                // (gap_unf_cpp_write_clobbers_fortran_variant).  A list-directed
                // READ
                // statement consumes the WHOLE record once its input list is
                // satisfied — the remainder is discarded and the next READ
                // starts at the next record (F2018 12.6.4.2 / the "the
                // record is skipped" rule; the same is why a driver's
                // `READ(u,*) N` never leaves `,IFST,ILST` behind for the
                // following statement).
                //
                // Without this, `READ(u,*) N` on the record `8 2 7` leaves
                // `2 7` in the stream and every later read is offset by two
                // fields — enough to turn a read-until-sentinel loop into a
                // spin (LAPACK's `sec` driver: schkec -> sget36/sget37 read
                // `N,IFST,ILST` records with a single-integer list, so the
                // leftover shifted `sget40` past the two sentinels and it
                // consumed the whole file, then spun reading EOF).
                //
                // Discard to the end of the current record.  Nothing to do
                // when the read already ended at its newline (or the record
                // is exhausted, where the file is simply exhausted too).
                if (!end_of_file) {
                    list_stream ls = _make_list_stream();
                    int c = ls.get();
                    // Nothing was consumed by this statement AT ALL and the
                    // input is already exhausted: that is the end-of-file
                    // condition (F2018 12.11), which an empty list
                    // (`read(u,*,iostat=ios)`) is defined to report.  Without
                    // this the discard loop below skipped to EOF and the read
                    // still answered 0, so a driver looping until `ios /= 0`
                    // spun forever (measured: gap_dg_list_read_8's `i /= 4`).
                    // A read that DID take values keeps its success: a last
                    // record without a trailing newline ends here too.
                    if (c == EOF && !_list_item_ok && !read_error) {
                        end_of_file = true;
                    }
                    while (c != '\n' && c != EOF)
                        c = ls.get();
                    ls.clear_err();
                }
            }
            // Unformatted sequential: handle record boundary (skip remaining bytes + end marker)
            // An empty READ (no I/O list — Fortran `READ(unit)` skips the next
            // record) never reaches the operator, overloads, so the header
            // marker is still unread.  Fortran semantics: the empty unformatted
            // read discards the ENTIRE next record (header marker + data +
            // trailer marker); consume the marker here so the fixup below
            // advances past data + trailer.  STREAM access has no record
            // markers — an empty read is a no-op there.
            if (is_unformatted && rec_num == 0 && !_unf_record_advanced && !_is_stream()) {
                if (!_unformatted_rec_marker_read)
                    _unformatted_read_marker();
                _skip_unformatted_record_body();
            }

            if (_rejected) {
                // Refused before any transfer (invalid REC= on this
                // connection): report its own code and message.
                read_error = true;
                iostat_ptr.assign(_reject_code);
                iomsg_ptr.assign(_reject_msg);
            } else if (_dt_spec >= 0) {
                // A DT descriptor edited an item that has no defined-I/O
                // procedure (see _dt_spec_error).  gfortran's message names
                // the item's 1-based position in the I/O list, then repeats
                // the format with a caret under the descriptor.
                read_error = true;
                end_of_file = false;
                iostat_ptr.assign(5006);
                std::string _m =
                    "Missing DTIO procedure or intrinsic type passed for item ";
                _append_uint(_m, (unsigned)(_dt_spec + 1));
                _m += " in formatted transfer\n";
                if (fmt) _m += fmt;
                _m += '\n';
                {
                    int _col = 0;
                    if (_dt_spec < (int)_r_widths().size())
                        _col = _r_widths()[_dt_spec];
                    if (_col > 0) _m.append((size_t)_col, ' ');
                }
                _m += '^';
                iomsg_ptr.assign(_m.c_str());
            } else if (_unf_corrupt) {
                // The record's header promised data the file does not hold.
                // This is a broken structure, NOT end-of-file, even though
                // the physical read ended at EOF (gfortran 5017).
                read_error = true;
                end_of_file = false;
                iostat_ptr.assign(5017);
                iomsg_ptr.assign("Unformatted file structure has been corrupted");
            } else if (_unf_short_record) {
                // The input list is longer than the record.  The items the
                // record did satisfy keep their values (gfortran 5016).
                read_error = true;
                end_of_file = false;
                iostat_ptr.assign(5016);
                iomsg_ptr.assign("I/O past end of record on unformatted file");
            } else if (direct_record_error != DIRECT_READ_OK) {
                // Direct-access record read failure: compiler-specific
                // positive IOSTAT.  OOB (record beyond EOF): gfortran 5002,
                // ifort 36.  Short read (record shorter than requested):
                // gfortran 5016, ifort 36 (generic direct-read error).
#ifdef F2C_COMPILER_IFORT
                iostat_ptr.assign(36);
#else
                iostat_ptr.assign(direct_record_error == DIRECT_READ_OOB ? 5002 : 5016);
#endif
            } else if (dtio_error) {
                // The DT item condition, with the code and message
                // _dtio_reject already assigned.
            } else if (read_error) {
                // Format mismatch or field parse failure: iostat > 0.
                // A LIST-DIRECTED input error reports gfortran's
                // ERROR_LIST_DIRECTED_READ (5010) rather than the formatted
                // read error (5005) — measured: `read(15,*,iostat=ios) i, j`
                // on "10  1!2" gives 5010, and the fixture asserts it.
                //
                // A DIRECT-access failure on a unit with no such record has
                // a compiler-specific code, the same pair the UNOPENED-unit
                // branch below already states: gfortran 5001, ifx 37
                // (measured on gap_dg_read_rec_iostat's `read(11,rec=21,...)`
                // with no fort.11 — gfortran 5001, ifx 37).  A unit reaches
                // THIS branch because it auto-connected to a `fort.<n>`
                // stream on first transfer (F2018 12.5.6.10), so the same
                // condition must not report a different number depending on
                // which side of that connection it is observed from.
#ifdef F2C_COMPILER_IFORT
                iostat_ptr.assign((rec_num != 0) ? 37 : 5005);
#else
                iostat_ptr.assign((rec_num != 0) ? 5001
                                                : (fmt ? 5005 : 5010));
#endif
            } else if (end_of_file || was_eof) {
                // End-of-file: iostat < 0
                // gfortran internal files: EOF after successful FORMATTED
                // reads is NOT an error — the records are padded with spaces
                // (PAD='YES'), so such reads succeed even when the stream is
                // exhausted.  A LIST-DIRECTED internal read has no fields to
                // pad: no more values is the end-of-file condition.
#if defined(F2C_COMPILER_GFORTRAN)
                if (unit_num == 0 && !read_error && fmt) {
                    iostat_ptr.assign(0);
                } else
#endif
                {
                    iostat_ptr.assign(iostat_end);
                    // The READ ran out of data: the logical position is now
                    // PAST the end-of-file record (see
                    // UnitInfo::eof_read_pending), which changes what the
                    // next BACKSPACE means.  Sequential connections only (a
                    // DIRECT/STREAM read past the end is an error, and an
                    // adopted stream's record bookkeeping belongs to the
                    // Fortran runtime, whose own BACKSPACE is delegated).
                    if (unit_num != 0 && rec_num == 0) {
                        if (UnitInfo* _eof_info = _unit_info()) {
                            if (!_eof_info->is_stream && !_eof_info->is_adopted)
                                _eof_info->eof_read_pending = true;
                        } else if (units().is_connected(unit_num)) {
                            try {
                                auto& _eof_info = units().get_info(unit_num);
                                if (!_eof_info.is_stream && !_eof_info.is_adopted)
                                    _eof_info.eof_read_pending = true;
                            } catch (...) {}
                        }
                    }
                }
                // No handler at all — no END=, no ERR=, no IOSTAT= — means
                // Fortran's own behaviour applies: a READ that runs out of
                // input TERMINATES the program.  gfortran prints
                // `Fortran runtime error: End of file` and exits non-zero.
                //
                // Leaving the list untouched instead (which is what happened)
                // makes a driver loop spin forever: `cget36.f:135` is
                // `READ( NIN, FMT = * )N, IFST, ILST` with no END=, so `N`
                // kept its previous value, `IF (N.EQ.0) RETURN` never fired,
                // and the driver re-read the exhausted unit — 2.7 GB of
                // `XERBLA was called from CTRSEN` before CTest ran out of
                // memory (`std::bad_alloc`).  Only reachable once R60 made the
                // complex-matrix reads actually consume the input.
                if (end_label == 0 && err_label == 0 && !iostat_ptr.is_bound()) {
                    f2c::runtime_error("End of file");
                }
            } else if (_list_pread_active() ? _list_err : (ferror(fp) != 0)) {
                iostat_ptr.assign(5007);
            } else if (!_eor_cond) {
                // A non-advancing statement that met its record's end has
                // already reported that condition (-2); a clean one reports
                // 0.  Overwriting here erased the end-of-record answer.
                iostat_ptr.assign(0);
            }
            // ── Non-advancing input (F2018 12.6.4.5) ──
            // A statement that consumed part of a record but not all of it
            // left the connection inside that record: publish it so the next
            // non-advancing READ resumes there, report SIZE= as the number
            // of characters this statement transferred, and raise the
            // end-of-record condition when the record ran out while items
            // were still owed.
            // Adopted Fortran-runtime stream: publish the byte offset where
            // this read stopped so the Fortran runtime's LOGICAL position
            // advances past the consumed record — a later native Fortran
            // READ on the same unit must continue at the next record
            // (gap_unf_fortran_read_after_cpp).  Covers unformatted,
            // list-directed and stream reads (the formatted path below
            // returns early and syncs inline).  The tracked offset lives on
            // the unit (the formatted path updates it inline; unformatted and
            // list-directed paths advance _pread_base directly via pread
            // without touching the shared kernel fd offset).
            if (!_info && unit_num != 0 && _pread_base >= 0 && units().is_adopted_unit(unit_num)) {
                if ((!fmt && !is_unformatted && rec_num == 0)
                        || (is_unformatted && _is_stream())) {
                    if (is_unformatted && _is_stream()) {
                        try { units().get_info(unit_num).set_unformatted_rec_end(_pread_base); } catch (...) {}
                    }
                    units().set_adopted_read_offset(unit_num, _pread_base);
                }
                units().sync_read_position_to_fortran(unit_num, units().adopted_read_offset(unit_num));
            }
            // Mixed build, C++-opened unit (non-adopted): the unit carries
            // a SECOND connection registered with the Fortran runtime
            // (open_unit → register_with_fortran_runtime).  Publish the
            // C++ read position so a later native Fortran READ/WRITE on
            // the unit continues after the record this read consumed
            // instead of the OPEN-time offset (gap_open_fortran_backspace:
            // without the push the runtime stays at BOF and the first
            // Fortran READ re-reads LINE 1; gap_open_fortran_backspace_
            // variant).  Adopted units are synced above from the tracked
            // pread offset — their kernel offset is a prefetch position
            // and never authoritative.  The record-boundary fixup above
            // ran first, so ftell() is exactly the next record start.
            const bool _reg_fort = __builtin_expect(_info != nullptr, 1)
                ? _info->registered_with_fortran
                : (unit_num != 0 && !units().is_adopted_unit(unit_num)
                   && units().registered_with_fortran(unit_num));
            if (unit_num != 0 && fp && _reg_fort) {
                long _read_end = ftell(fp);
                // Read-path position push (sync_read_position_to_fortran):
                // FLUSH (discard the runtime's stale read-ahead) + FSEEK
                // (move its logical position) instead of the close+reopen
                // that sync_position_to_fortran uses for registered units.
                // The reopen's extra effect — refreshing gfortran's cached
                // file_length — is only needed for WRITE-side size
                // semantics; a READ never changes file size, so the
                // ~70-fstat reopen per statement is pure waste (MYSTRAN
                // reads the deck card-by-card: 137K reopens on the slowest
                // deck).  The read-ahead discard that gap_open_fortran_
                // backspace needs is done by FLUSH (verified: gfortran
                // _gfortran_flush_i4 discards read-ahead).
                if (_read_end >= 0) units().sync_read_position_to_fortran(unit_num, _read_end);
            }
            if (owns_fp) { fclose(fp); fp = nullptr; }
            if (_fmem_buf) { delete[] _fmem_buf; _fmem_buf = nullptr; }
        } else {
            // Unopened unit: use compiler-specific iostat codes
            // ifort: 37 (direct access) / 29 (sequential);
            // gfortran fallback: 5001 (direct access) / -1 (sequential, EOF-like)
#ifdef F2C_COMPILER_IFORT
            iostat_ptr.assign((rec_num != 0) ? 37 : 29);
#else
            iostat_ptr.assign((rec_num != 0) ? 5001 : -1);
#endif
        }
    }
};

// ── Factory functions ──
inline read_builder read(int unit, const char* fmt) {
    f2c::f2c_sync_position_from_fortran(unit);
    FILE* _fp = nullptr;
    UnitInfo* _ip = units().resolve_read_unit(unit, _fp);
    return read_builder(_fp, fmt, unit, _ip);
}

template<typename Fmt,
         std::enable_if_t<_is_scalar_char_fmt_v<Fmt>, int> = 0>
inline read_builder read(int unit, const Fmt& fmt) {
    f2c::f2c_sync_position_from_fortran(unit);
    FILE* _fp = nullptr;
    UnitInfo* _ip = units().resolve_read_unit(unit, _fp);
    return read_builder(_fp, _materialize_char_fmt(fmt), unit, _ip);
}

inline read_builder read(int unit) {
    f2c::f2c_sync_position_from_fortran(unit);
    UnitManager& U = units();
    FILE* _fp = nullptr;
    UnitInfo* _ip = U.resolve_read_unit(unit, _fp);
    auto r = read_builder(_fp, unit, _ip);
    // Auto-detect unformatted mode from unit info
    UnitInfo* _chk = _ip ? _ip : U.find_info(unit);
    if (_chk && _chk->is_unformatted)
        r.is_unformatted = true;
    return r;
}

// ── Hollerith format from integer array ──
// Fortran:  INTEGER FRMT(10);  READ(U, FRMT, ERR=...) BUF
// C++:      f2c::read(7, frmt), buf;
// The format characters are packed into the integer array words by
// f2c::hollerith<f2c_i4>; decode the bytes back into a format
// string.  Mirrors the WRITE-side overloads in write.h.
template<int N>
inline read_builder read(int unit, const f2c::arr<f2c_i4, N>& fmt_arr) {
    static thread_local std::string _fmt_buf;
    _fmt_buf.clear();
    int cap = fmt_arr.capacity();
    for (int ai = 0; ai < cap; ++ai) {
        uint64_t val = static_cast<uint64_t>(fmt_arr(ai + 1));
        for (int bi = 0; bi < static_cast<int>(sizeof(f2c_i4)); ++bi) {
            char c = static_cast<char>((val >> (bi * 8)) & 0xFF);
            if (c == '\0') break;
            _fmt_buf.push_back(c);
        }
    }
    // Trim trailing spaces
    while (!_fmt_buf.empty() && _fmt_buf.back() == ' ') _fmt_buf.pop_back();
    // Mixed build: pull the Fortran runtime's logical position before
    // reading (see read(int, const char*) above).
    f2c::f2c_sync_position_from_fortran(unit);
    return read_builder(units().get_transfer_fp(unit, true), _fmt_buf.c_str(), unit);
}

// A Hollerith format array whose element type is the file's DEFAULT INTEGER
// (f2c_i8 under -i8).  The element WIDTH is not the character count: a 4H
// constant packed into an 8-byte element leaves the remaining bytes as
// SPACES, and emitting those pads the format with stray blanks —
// `(I4,` + 4 pads + `1X,F` + 4 pads ... no longer decodes as the Fortran
// source wrote it, and the READ fails (gap_read_int_array_format).  A
// Hollerith constant's characters therefore run up to the first pad or NUL,
// whichever comes first, and the array's trailing all-blank elements
// contribute nothing.
template<typename E, int N,
         typename std::enable_if<!std::is_same<E, f2c_i4>::value, int>::type = 0>
inline read_builder read(int unit, const f2c::arr<E, N>& fmt_arr) {
    // The buffer must OUTLIVE the returned builder: read_builder holds a
    // `const char* fmt` borrowed pointer (see its constructor) and the parse
    // happens when the statement's items are read, after this function has
    // returned.  A local std::string left that pointer dangling and the READ
    // silently produced zeros.  thread_local, like the fixed_arr overload
    // below; a Fortran READ statement's format does not nest.
    static thread_local std::string buf;
    buf.clear();
    // Fortran one); the WRITE-side decoder uses it the same way.  Using the
    // 1-based form here skipped the last element and read one past the end.
    int cap = fmt_arr.capacity();
    for (int ai = 0; ai < cap; ++ai) {
        unsigned char raw[sizeof(E)];
        E e = fmt_arr(ai + 1);
        std::memcpy(raw, &e, sizeof(E));
        int nc = 0;
        while (nc < static_cast<int>(sizeof(E)) && raw[nc] != '\0' && raw[nc] != ' ')
            ++nc;
        if (nc == 0) continue;   // an all-blank element is padding, not format
        for (int bi = 0; bi < nc; ++bi) buf.push_back(static_cast<char>(raw[bi]));
    }
    return read(unit, buf.c_str());
}

// ── Hollerith format from REAL array ──
// NASTRAN stores format strings in REAL arrays (FF(1)=4H(I5): the
// characters are packed into the REAL bit pattern by f2c::hollerith
// <f2c_r4>).  Decode the bytes back into a format string.
template<int N>
inline read_builder read(int unit, const f2c::arr<f2c_r4, N>& fmt_arr) {
    static thread_local std::string _fmt_buf;
    _fmt_buf.clear();
    int cap = fmt_arr.capacity();
    for (int ai = 0; ai < cap; ++ai) {
        f2c_r4 fval = fmt_arr(ai + 1);
        char bytes[sizeof(f2c_r4)];
        std::memcpy(bytes, &fval, sizeof(f2c_r4));
        for (size_t bi = 0; bi < sizeof(f2c_r4); ++bi) {
            char c = bytes[bi];
            if (c == '\0') break;
            _fmt_buf.push_back(c);
        }
    }
    // Trim trailing spaces
    while (!_fmt_buf.empty() && _fmt_buf.back() == ' ') _fmt_buf.pop_back();
    // Mixed build: pull the Fortran runtime's logical position before
    // reading (see read(int, const char*) above).
    f2c::f2c_sync_position_from_fortran(unit);
    return read_builder(units().get_transfer_fp(unit, true), _fmt_buf.c_str(), unit);
}

// ── Character array format ──
// Fortran:  CHARACTER*1 FMT(10);  READ(U, FMT) val
// C++:      f2c::read(7, fmt), val;
// A CHARACTER array may serve as the format specification: its elements
// are concatenated (in array order, each at its declared length) into a
// format string.  Trailing blanks in a format specification are ignored
// by the Fortran format processor, so they are trimmed here.
//
// Constrained on the ELEMENT type, not the container name, for the reason
// spelled out at the matching WRITE overload (write.h): naming containers
// makes every new array family silently match nothing.  Whatever array
// arrives — arr, farrs, or a farrs_view dummy — its elements are
template<typename E, int Rank, bool OneBased,
         std::enable_if_t<!is_fstring<E>::value, int> = 0>
inline read_builder read(int unit, const f2c::dyn_view<E, Rank, OneBased>& fmt_arr) {
    return read(unit, fmt_arr.to_arr());
}

template<typename E, int... Spec,
         std::enable_if_t<!is_fstring<E>::value, int> = 0>
inline read_builder read(int unit, const f2c::farrs_view<E, Spec...>& fmt_arr) {
    return read(unit, fmt_arr.to_arr());
}

template<typename FmtArr,
         typename E = std::decay_t<decltype(
             std::declval<const FmtArr&>().flat_elem(0))>,
         std::enable_if_t<!_is_scalar_char_fmt_v<FmtArr> && is_fstring<E>::value, int> = 0>
inline read_builder read(int unit, const FmtArr& fmt_arr) {
    static thread_local std::string _fmt_buf;
    _fmt_buf.clear();
    int cap = (int)fmt_arr.capacity();
    for (int ai = 0; ai < cap; ++ai) {
        auto el = fmt_arr.flat_elem(ai);
        // ``el.capacity()`` rather than ``E::capacity()``: the trait also
        // admits proxies whose capacity() is non-static, and an ill-formed
        // call in the BODY is a hard error, not a SFINAE rejection.
        _fmt_buf.append(el.data(), el.capacity());
    }
    // Trim trailing spaces
    while (!_fmt_buf.empty() && _fmt_buf.back() == ' ') _fmt_buf.pop_back();
    // Mixed build: pull the Fortran runtime's logical position before
    // reading (see read(int, const char*) above).
    f2c::f2c_sync_position_from_fortran(unit);
    return read_builder(units().get_transfer_fp(unit, true), _fmt_buf.c_str(), unit);
}

// Read from internal file (CHARACTER variable)
template<size_t N>
inline read_builder sscanf(const fstring<N>& buf, const char* fmt = nullptr) {
    if (fmt) {
        // Fast path: formatted internal read straight from the source
        // buffer — no fmemopen/FILE*/fgetc per statement.
        return read_builder(buf.data(), buf.capacity(), fmt);
    }
    FILE* fp = fmemopen((void*)buf.data(), buf.capacity(), "r");
    read_builder r(fp); r.owns_fp = true;
    return r;
}

// Read from internal file — COMMON/EQUIVALENCE CHARACTER scalar (common_ref<fstring<N>>).
template<typename T>
inline read_builder sscanf(const common_ref<T>& buf, const char* fmt = nullptr) {
    return sscanf(static_cast<const T&>(buf), fmt);
}

// Read from internal file - fstring_view overload (for CHARACTER*(*) parameters)
inline read_builder sscanf(const fstring_view& buf, const char* fmt = nullptr) {
    if (fmt) {
        // Fast path: formatted internal read straight from the source buffer.
        return read_builder(buf.data(), buf.len(), fmt);
    }
    FILE* fp = fmemopen(const_cast<char*>(buf.data()), buf.len(), "r");
    read_builder r(fp); r.owns_fp = true;
    return r;
}

// Read from internal file - scalar CHARACTER format operand (including
// assumed-length `fstring_view`, substrings, `fortran_char`, and `fstring<N>`).
template<typename Buf, typename Fmt,
         std::enable_if_t<_is_scalar_char_fmt_v<Buf>
                          && _is_scalar_char_fmt_v<Fmt>, int> = 0>
inline read_builder sscanf(const Buf& buf, const Fmt& fmt) {
    if constexpr (std::is_same_v<std::decay_t<Buf>, std::string>) {
        return read_builder(std::string(buf), _materialize_char_fmt(fmt));
    } else {
        return read_builder(_sptr(buf), _slen(buf),
                            _materialize_char_fmt(fmt));
    }
}

// Read from an ARRAY internal file (F2018 12.6.2.2: the records of an
// internal file that is a CHARACTER ARRAY are its elements, in array element
// order).  The elements are joined with a record separator — newline, the
// separator the formatted internal reader already understands — each padded
// to its own length, which IS its record length.  Generic over the array-like
// operand so a whole array, a section and a strided section all take this one
// path (every such view exposes ``size``/``flat_elem``).
template<typename Target>
inline read_builder sscanf_array(const Target& buf, const char* fmt = nullptr) {
    std::string src;
    const int n = static_cast<int>(buf.size());
    src.reserve(static_cast<size_t>(n) * 16 + 1);
    for (int i = 0; i < n; ++i) {
        auto&& el = buf.flat_elem(i);
        if (i) src.push_back('\n');
        src.append(el.data(), el.capacity());
    }
    return read_builder(std::move(src), fmt);
}

// Scalar CHARACTER format operand (including assumed-length `fstring_view`,
// substrings, deferred-length `fortran_char`, and `fstring<N>`).
template<typename Target, typename Fmt,
         std::enable_if_t<_is_scalar_char_fmt_v<Fmt>, int> = 0>
inline read_builder sscanf_array(const Target& buf, const Fmt& fmt) {
    std::string src;
    const int n = static_cast<int>(buf.size());
    src.reserve(static_cast<size_t>(n) * 16 + 1);
    for (int i = 0; i < n; ++i) {
        auto&& el = buf.flat_elem(i);
        if (i) src.push_back('\n');
        src.append(el.data(), el.capacity());
    }
    return read_builder(std::move(src), _materialize_char_fmt(fmt));
}

// Read from internal file - std::string overload (for substrings)
inline read_builder sscanf(const std::string& buf, const char* fmt = nullptr) {
    if (fmt) {
        // Owning path: `buf` may be a temporary std::string (e.g. substring)
        // destroyed before the read_builder executes its items.
        return read_builder(std::string(buf), fmt);
    }
    size_t n = buf.size();
    char* copy = new char[n > 0 ? n : 1];
    if (n > 0) std::memcpy(copy, buf.data(), n);
    else copy[0] = '\0';
    FILE* fp = fmemopen(copy, n, "r");
    read_builder r(fp);
    r.owns_fp = (fp != nullptr);
    r._fmem_buf = copy;
    return r;
}

// Read from internal file - fstring_dyn overload (automatic-length
// CHARACTER, e.g. CHARACTER(LEN=LEN(dummy)) — fixed length at entry,
// runtime-sized, space-padded).  Mirror of the fstring_view overload:
// the declared length (len() == capacity()) is the record length.
inline read_builder sscanf(const fstring_dyn& buf, const char* fmt = nullptr) {
    if (fmt) {
        // Fast path: formatted internal read straight from the source buffer.
        return read_builder(buf.data(), buf.len(), fmt);
    }
    FILE* fp = fmemopen(const_cast<char*>(buf.data()), buf.len(), "r");
    read_builder r(fp); r.owns_fp = true;
    return r;
}

// Read from an internal file that is a DEFERRED-length CHARACTER
// (``character(:), allocatable :: msg``) — the compiler's own descriptor
// object, which is what such a variable IS in this runtime.  The record
// length is the LEN parameter's current value, read off the descriptor
// exactly as the ``fstring_dyn`` overload above reads it off its own; the
// bytes are its allocated storage.  Without this overload the internal READ
// had no candidate at all (measured: gap_dg_newunit_5's ``read(message, *)
// this`` on ``character(len=:), allocatable :: message``).
inline read_builder sscanf(const fortran_char& buf, const char* fmt = nullptr) {
    if (fmt) {
        return read_builder(buf.data(), buf.len(), fmt);
    }
    FILE* fp = fmemopen(const_cast<char*>(buf.data()), buf.len(), "r");
    read_builder r(fp); r.owns_fp = true;
    return r;
}

// ═══════════════════════════════════════════════════════════════
// INQUIRE builders — by unit or by file
//
//   Fortran:  INQUIRE(FILE='x.txt', EXIST=ex)
//   C++:      f2c::inquire_file("x.txt").exist(ex);
//
//   Fortran:  INQUIRE(UNIT=10, OPENED=op, NAME=nm)
//   C++:      f2c::inquire(10).opened(op).name(nm);
// ═══════════════════════════════════════════════════════════════
struct inquire_unit_builder {
    int unit;
    f2c::detail::logical_sink exist_;
    f2c::detail::logical_sink opened_;
    // INQUIRE targets are the declared variable's own type (f2c_i4 or
    // f2c_i8), never a build-time default kind, so bind a writer chosen
    // from the type at the call site instead of an int*.
    f2c::detail::int_sink number_;
    f2c::detail::logical_sink named_;
    char* name_    = nullptr;
    int   name_len = 0;
    char* access_      = nullptr;
    int   access_len   = 0;
    char* sequential_  = nullptr;
    int   sequential_len = 0;
    char* direct_      = nullptr;
    int   direct_len   = 0;
    char* blank_       = nullptr;
    int   blank_len    = 0;
    char* formatted_    = nullptr;
    int   formatted_len = 0;
    char* form_         = nullptr;
    int   form_len      = 0;
    // Round-25 audit, F4: the four CHARACTER-valued queries.  OPEN already
    // carried the same four; INQUIRE had no sink for them, so the emitted
    // call could not have set them even once the IR carried the names.
    char* action_       = nullptr;
    int   action_len    = 0;
    char* position_     = nullptr;
    int   position_len  = 0;
    char* delim_        = nullptr;
    int   delim_len     = 0;
    char* pad_          = nullptr;
    int   pad_len       = 0;
    // Round-26 audit, R26-7: UNFORMATTED= and STREAM= are CHARACTER queries
    // like FORMATTED=; only FORMATTED had a sink.
    char* unformatted_  = nullptr;
    int   unformatted_len = 0;
    char* stream_       = nullptr;
    int   stream_len    = 0;
    f2c::detail::int_sink recl_;
    f2c::detail::int_sink nextrec_;
    f2c::detail::int_sink pos_;
    f2c::detail::int_sink size_;
    iostat_var iostat_ptr_;
    bool _executed = false;
    bool _ok = true;

    explicit inquire_unit_builder(int u) : unit(u) {}
    inquire_unit_builder(const inquire_unit_builder&) = delete;
    inquire_unit_builder& operator=(const inquire_unit_builder&) = delete;

    template<typename T> inquire_unit_builder& exist(T&& v)   { exist_.bind(v); return *this; }
    template<typename T> inquire_unit_builder& opened(T&& v)  { opened_.bind(v); return *this; }
    template<typename T> inquire_unit_builder& number(T&& v)  { number_.bind(v); return *this; }
    template<typename T> inquire_unit_builder& named(T&& v)   { named_.bind(v); return *this; }
    template<typename T> inquire_unit_builder& recl(T&& v)    { recl_.bind(v); return *this; }
    template<typename T> inquire_unit_builder& nextrec(T&& v) { nextrec_.bind(v); return *this; }
    template<typename T> inquire_unit_builder& pos(T&& v)     { pos_.bind(v); return *this; }
    template<typename T> inquire_unit_builder& size(T&& v)    { size_.bind(v); return *this; }
    inquire_unit_builder& name(char* buf, int len)   { name_ = buf; name_len = len; return *this; }
    inquire_unit_builder& access(char* buf, int len) { access_ = buf; access_len = len; return *this; }
    inquire_unit_builder& sequential(char* buf, int len) { sequential_ = buf; sequential_len = len; return *this; }
    inquire_unit_builder& direct(char* buf, int len) { direct_ = buf; direct_len = len; return *this; }
    inquire_unit_builder& blank(char* buf, int len)  { blank_ = buf; blank_len = len; return *this; }
    inquire_unit_builder& formatted(char* buf, int len) { formatted_ = buf; formatted_len = len; return *this; }
    inquire_unit_builder& form(char* buf, int len)      { form_ = buf; form_len = len; return *this; }
    // Round-25 audit, F4.
    inquire_unit_builder& action(char* buf, int len)    { action_ = buf; action_len = len; return *this; }
    inquire_unit_builder& position(char* buf, int len)  { position_ = buf; position_len = len; return *this; }
    inquire_unit_builder& delim(char* buf, int len)     { delim_ = buf; delim_len = len; return *this; }
    inquire_unit_builder& pad(char* buf, int len)       { pad_ = buf; pad_len = len; return *this; }
    // Round-26 audit, R26-7.
    inquire_unit_builder& unformatted(char* buf, int len) { unformatted_ = buf; unformatted_len = len; return *this; }
    inquire_unit_builder& stream(char* buf, int len)      { stream_ = buf; stream_len = len; return *this; }
    template<typename T>
    inquire_unit_builder& iostat(T&& v) { iostat_ptr_.bind(v); return *this; }

    static void _inq_copy(char* buf, int buflen, const std::string& val) {
        if (!buf || buflen <= 0) return;
        size_t copy = std::min((size_t)buflen, val.size());
        std::memcpy(buf, val.c_str(), copy);
        std::memset(buf + copy, ' ', buflen - copy);  // ensure null termination for safety
    }

    /// Execute the inquire operation and return success status.
    bool exec() {
        if (_executed) return _ok;
        _executed = true;
        // A DEFINED-I/O procedure's unit for an INTERNAL file is not a
        // connection (see runtime/unit_manager.h's internal_io_frame block),
        // so no specifier of it can be answered: INQUIRE reports its own
        // "this is an internal file" error and leaves the answers undefined.
        // Both reference processors were measured on the shape a defined-I/O
        // procedure uses (``INQUIRE(UNIT=lun, SIZE=n, IOSTAT=ios)`` with
        // ``lun`` the unit handed to it): gfortran answers 5018, ifort 90.
        if (is_active_internal_unit(unit)) {
            _ok = false;
#ifdef F2C_COMPILER_IFORT
            if (iostat_ptr_.is_bound()) iostat_ptr_.assign(90);
#else
            if (iostat_ptr_.is_bound()) iostat_ptr_.assign(5018);
#endif
            return _ok;
        }
        auto& info = units().get_info(unit);
        _ok = true;
        // EXIST= asks whether the UNIT exists, not whether it is currently
        // connected (F2018 12.10.2.13: "the unit exists").  A non-negative
        // unit number is a valid external unit whether or not anything is
        // connected to it (gfortran answers true for every one of 10..100 on
        // an unopened unit), while a negative one is not a unit a program may
        // address at all (measured: gfortran answers false for -42).
        exist_.assign(unit >= 0);
        opened_.assign(info.is_open);
        number_.assign(unit);
        named_.assign(!info.filename.empty());
        if (name_ && name_len > 0)
            _inq_copy(name_, name_len, info.filename);
        // ACCESS= is the connection's own access mode (F2018 12.10.2.22),
        // upper-cased: the OPEN that established the unit is the authority.
        // Only DIRECT/otherwise were distinguished, so every STREAM
        // connection answered "SEQUENTIAL" (measured on gfortran 15.2: a
        // unit opened ACCESS='STREAM' inquires "STREAM").  For a unit that is
        // not connected the standard says UNDEFINED / UNKNOWN / UNKNOWN, which
        // is also what gfortran answers (measured on unit 99).
        if (access_ && access_len > 0) {
            std::string acc = info.access;
            for (auto& c : acc) c = toupper((unsigned char)c);
            _inq_copy(access_, access_len, info.is_open ? acc : "UNDEFINED");
        }
        // A STREAM connection is neither SEQUENTIAL nor DIRECT: gfortran
        // answers NO to both (measured on formatted and unformatted streams).
        if (sequential_ && sequential_len > 0) {
            std::string acc = info.access;
            for (auto& c : acc) c = toupper((unsigned char)c);
            _inq_copy(sequential_, sequential_len,
                      !info.is_open ? "UNKNOWN"
                                    : ((acc == "SEQUENTIAL") ? "YES" : "NO"));
        }
        if (direct_ && direct_len > 0) {
            std::string acc = info.access;
            for (auto& c : acc) c = toupper((unsigned char)c);
            _inq_copy(direct_, direct_len,
                      !info.is_open ? "UNKNOWN"
                                    : ((acc == "DIRECT") ? "YES" : "NO"));
        }
        if (blank_ && blank_len > 0)
            _inq_copy(blank_, blank_len, "NULL");
        if (recl_.bound()) {
            auto& info2 = units().get_info(unit);
            // info.recl is stored byte-normalized only for UNFORMATTED
            // connections (× RECL unit); FORMATTED RECL is in characters
            // (== bytes) and stored as-is.  INQUIRE(RECL=) must answer in
            // the user's original unit.
            //
            // An UNCONNECTED unit has no record length: the standard fixes
            // the answer as -1 (F2018 12.10.2.26, N2137), and a connected
            // FORMATTED SEQUENTIAL one has no limit — gfortran answers
            // ``huge(0_8) - huge(0_4) - 1`` for the 8-byte query and
            // ``huge(0)`` for the 4-byte one, so the value IS the field's
            // width, not a constant (measured:
            // gap_dg_inquire_recl_f2018's first three checks).
            if (!info2.is_open) {
                recl_.assign(-1);
            } else if (info2.is_stream) {
                // F2018 12.10.2.26 (N2137): a STREAM connection has no
                // record length — the answer is -2, distinct from the -1 of
                // an unconnected unit.
                recl_.assign(-2);
            } else if (!info2.is_unformatted && info2.is_sequential
                       && info2.recl <= 0) {
                // The 8-byte answer is gfortran's own arithmetic on the two
                // kinds' maxima (``huge(0_8) - huge(0_4) - 1``); the 4-byte
                // one is simply the target's ``huge``.
                recl_.assign(recl_.width() >= 8
                             ? (long long)0x7fffffffffffffffLL - 0x7fffffffLL - 1
                             : (long long)0x7fffffffLL);
            } else {
                recl_.assign(info2.recl
                             / (info2.is_unformatted
                                ? f2c_unformatted_recl_unit() : 1));
                if (recl_.value() <= 0) recl_.assign(40);
            }
        }
        if (nextrec_.bound()) {
            // NEXTREC is defined only for DIRECT access (F2018 12.11.1);
            // gfortran answers 0 on a SEQUENTIAL or STREAM connection at every
            // state — just opened, after a read, after REWIND.  The previous
            // form (ftell/recl + 1) answered a record number for every
            // connection, i.e. 1/6/11 where gfortran answers 0 (round-26
            // audit O3).
            std::string acc2 = info.access;
            for (auto& c : acc2) c = toupper((unsigned char)c);
            if (acc2 != "DIRECT") {
                nextrec_.assign(0);
            } else {
                int reclen = info.recl > 0 ? info.recl : 1;
                long pos = info.fp ? ftell(info.fp) : 0;
                nextrec_.assign((int)(pos / reclen) + 1);
            }
        }
        // POS=/SIZE= (round-24 audit, F-8).  POS is the current stream
        // position in the connection's own units (1-based characters for a
        // FORMATTED stream, as gfortran reports it); SIZE is the total
        // length.  Both read UnitInfo directly — no new cached state.
        if (pos_.bound()) {
            // POS= is the position of the last data transfer, NOT the 1-based
            // stream offset: gfortran answers 0 before any I/O and the byte
            // offset AFTER it (verified: 0 before a READ, 4 after reading
            // 'ABCD' from a 21-byte file).
            //
            // ftell() alone is wrong because the read path buffers deeply: it
            // sits at EOF (21) while the program has consumed only 4.  The
            // runtime already tracks the logical offset it has consumed
            // (``read_offset``, the same value the adopted-read bridge
            // publishes), so that is the authority; ftell is the fallback for
            // a unit the runtime does not track.
            auto& in4 = units().get_info(unit);
            std::string acc5 = in4.access;
            for (auto& c : acc5) c = toupper((unsigned char)c);
            long long here = units().adopted_read_offset(unit);
            if (in4.is_open && in4.fp) {
                in4.flush_pending_output(in4.fp);
                long t = ftell(in4.fp);
                // ftell is 0-based and, for the read path, sits at EOF where
                // the runtime has consumed only part of the file — so it is
                // the fallback, never the authority (see io.h read_builder).
                if (here <= 0) here = (t < 0) ? 0 : (long long)t;
                (void)t;
            }
            // STREAM: POS is the position of the NEXT character, 1-based
            // (F2018 12.11.1).  A fresh stream is at 1, and n characters
            // written leave it at n+1.
            if (acc5 == "STREAM") here += 1;
            // A sequential connection that has just been rewound sits at
            // character 1 of record 1, not at byte offset 0.
            else if (units().at_rewind_pos(unit)) here = 1;
            pos_.assign(here);
        }
        if (size_.bound()) {
            auto& in5 = units().get_info(unit);
            // An UNCONNECTED unit has no size: the standard fixes the answer
            // as -1 (F2018 12.10.2.26, N2137), the same value it gives
            // RECL= below.  Measured on gfortran 15.2 and ifort 2021.4: a
            // never-connected unit AND a CLOSEd one both answer -1.  The
            // previous form measured ``ftell(nullptr)`` as 0, i.e. it
            // reported an empty file for a unit that has no file at all.
            long end = -1;
            if (in5.is_open && in5.fp) {
                // Flush pending user-space unformatted or fast-append output
                // and invalidate position caches while PRESERVING
                // nonadv_pending (R3: INQUIRE(SIZE=) during non-advancing
                // READ must not discard the pending record).
                in5.flush_pending_output(in5.fp);
                long cur = ftell(in5.fp);
                if (fseek(in5.fp, 0, SEEK_END) == 0) end = ftell(in5.fp);
                if (cur >= 0) fseek(in5.fp, cur, SEEK_SET);   // restore
            }
            if (end < 0) end = -1;
            size_.assign((long long)end);
        }
        if (formatted_ && formatted_len > 0) {
            auto& info3 = units().get_info(unit);
            // The FORM flag, not the stored spelling: OPEN records what the
            // program wrote (a lower-case form= reached here verbatim), so
            // comparing the string case-sensitively answered "YES" for an
            // unformatted connection (measured: form="unformatted").
            std::string val = info3.is_open
                ? (info3.is_unformatted ? "NO" : "YES")
                : "UNKNOWN";
            _inq_copy(formatted_, formatted_len, val);
        }
        // UNFORMATTED= and STREAM= are the same question a third time; both
        // come from the connection, and both are UNKNOWN when the unit is not
        // connected — matching gfortran.  STREAM= reads the connection class
        // (is_stream): this runtime DOES open ACCESS='STREAM' units, so the
        // old constant "NO" was wrong for every one of them.
        if (unformatted_ && unformatted_len > 0) {
            auto& info6 = units().get_info(unit);
            std::string uf = !info6.is_open ? "UNKNOWN"
                : (info6.is_unformatted ? "YES" : "NO");
            _inq_copy(unformatted_, unformatted_len, uf);
        }
        if (stream_ && stream_len > 0) {
            auto& info7 = units().get_info(unit);
            _inq_copy(stream_, stream_len,
                      !info7.is_open ? "UNKNOWN" : (info7.is_stream ? "YES" : "NO"));
        }
        if (form_ && form_len > 0) {
            // FORM= of the connection, from UnitInfo.form — the same
            // authority `f2c::write(u)` / `f2c::read(u)` auto-detection
            // reads, so an adopted UNFORMATTED unit answers "UNFORMATTED"
            // (gap_unf_fortran_open_variant).  Uppercase-normalized like
            // the access_/direct_ derivations above.
            std::string f = units().get_info(unit).form;
            for (auto& c : f) c = toupper((unsigned char)c);
            _inq_copy(form_, form_len, (f == "UNFORMATTED") ? "UNFORMATTED" : "FORMATTED");
        }
        // Round-25 audit, F4: ACTION/POSITION/DELIM/PAD.  Every value comes
        // from UnitInfo — the same record OPEN wrote when it established the
        // connection — so INQUIRE reports what the unit actually is rather
        // than a guess.  Upper-cased like the access_/form_ answers above;
        // gfortran's documented defaults (ASIS position, NONE delim, YES pad)
        // are what UnitInfo holds for an OPEN that did not specify them.
        if (action_ && action_len > 0) {
            std::string a = units().get_info(unit).action;
            for (auto& c : a) c = toupper((unsigned char)c);
            _inq_copy(action_, action_len, a.empty() ? "READWRITE" : a);
        }
        if (position_ && position_len > 0) {
            std::string p = units().get_info(unit).position;
            for (auto& c : p) c = toupper((unsigned char)c);
            _inq_copy(position_, position_len, p.empty() ? "ASIS" : p);
        }
        if (delim_ && delim_len > 0) {
            std::string d = units().get_info(unit).delim;
            for (auto& c : d) c = toupper((unsigned char)c);
            // DELIM= is defined only for a connected FORMATTED unit; an
            // unformatted (or unconnected) one answers UNDEFINED, which is
            // what gfortran reports — the OPEN's stored NONE is not the
            // answer for a connection where delimiters cannot apply.
            auto& in8 = units().get_info(unit);
            if (!in8.is_open || in8.is_unformatted) {
                _inq_copy(delim_, delim_len, "UNDEFINED");
            } else {
                _inq_copy(delim_, delim_len, d.empty() ? "NONE" : d);
            }
        }
        if (pad_ && pad_len > 0) {
            std::string q = units().get_info(unit).pad;
            for (auto& c : q) c = toupper((unsigned char)c);
            _inq_copy(pad_, pad_len, q.empty() ? "YES" : q);
        }
        if (iostat_ptr_.is_bound()) {
            iostat_ptr_.assign(_ok ? 0 : 5001);
        }
        return _ok;
    }

    ~inquire_unit_builder() {
        if (!_executed) exec();
    }
};

inline inquire_unit_builder inquire(int unit) {
    return inquire_unit_builder(unit);
}

struct inquire_file_builder {
    // Owned, trimmed copy of the queried file name.  Fortran ignores
    // trailing blanks in INQUIRE/OPEN file names (same rule as
    // open_builder::file); the raw source may be a non-NUL-terminated
    // space-padded fstring<N>, so we must copy by length, not by c_str().
    std::string filename_;
    f2c::detail::logical_sink exist_;
    f2c::detail::logical_sink opened_;
    f2c::detail::logical_sink named_;
    f2c::detail::int_sink number_;
    f2c::detail::int_sink recl_;
    f2c::detail::int_sink nextrec_;
    f2c::detail::int_sink pos_;
    f2c::detail::int_sink size_;
    char* name_buf   = nullptr;
    int   name_len   = 0;
    char* form_buf   = nullptr;
    int   form_len   = 0;
    char* access_buf = nullptr;
    int   access_len = 0;
    char* direct_buf = nullptr;
    int   direct_len = 0;
    char* sequential_buf = nullptr;
    int   sequential_len = 0;
    char* blank_buf  = nullptr;
    int   blank_len  = 0;
    char* formatted_buf = nullptr;
    int   formatted_len = 0;
    char* unformatted_buf = nullptr;
    int   unformatted_len = 0;
    char* stream_buf = nullptr;
    int   stream_len = 0;
    iostat_var iostat_ptr_;
    bool _executed = false;
    bool _ok = true;

    inquire_file_builder(const char* f) : filename_(f ? f : "") { trim_filename(filename_); }
    inquire_file_builder(const fstring_view& f) {
        if (f.data()) filename_.assign(f.data(), f.len());
        trim_filename(filename_);
    }
    inquire_file_builder(const inquire_file_builder&) = delete;
    inquire_file_builder& operator=(const inquire_file_builder&) = delete;

    template<typename T> inquire_file_builder& exist(T&& v)   { exist_.bind(v); return *this; }
    template<typename T> inquire_file_builder& opened(T&& v)  { opened_.bind(v); return *this; }
    template<typename T> inquire_file_builder& named(T&& v)   { named_.bind(v); return *this; }
    template<typename T> inquire_file_builder& number(T&& v)  { number_.bind(v); return *this; }
    template<typename T> inquire_file_builder& recl(T&& v)    { recl_.bind(v); return *this; }
    template<typename T> inquire_file_builder& nextrec(T&& v) { nextrec_.bind(v); return *this; }
    template<typename T> inquire_file_builder& pos(T&& v)     { pos_.bind(v); return *this; }
    template<typename T> inquire_file_builder& size(T&& v)    { size_.bind(v); return *this; }
    inquire_file_builder& name(char* buf, int len)   { name_buf = buf; name_len = len; return *this; }
    inquire_file_builder& form(char* buf, int len)   { form_buf = buf; form_len = len; return *this; }
    inquire_file_builder& access(char* buf, int len) { access_buf = buf; access_len = len; return *this; }
    inquire_file_builder& direct(char* buf, int len) { direct_buf = buf; direct_len = len; return *this; }
    inquire_file_builder& sequential(char* buf, int len) { sequential_buf = buf; sequential_len = len; return *this; }
    inquire_file_builder& blank(char* buf, int len)  { blank_buf = buf; blank_len = len; return *this; }
    inquire_file_builder& formatted(char* buf, int len) { formatted_buf = buf; formatted_len = len; return *this; }
    // UNFORMATTED= / STREAM= — the two remaining CHARACTER queries, the same
    // pair the unit builder answers (F2018 12.10.2.31 / 12.10.2.30).  They
    // were wired on the unit side only, so ``INQUIRE(FILE=..., STREAM=s)``
    // did not compile at all ("'inquire_file_builder' has no member named
    // 'stream'").
    inquire_file_builder& unformatted(char* buf, int len) { unformatted_buf = buf; unformatted_len = len; return *this; }
    inquire_file_builder& stream(char* buf, int len)      { stream_buf = buf; stream_len = len; return *this; }
    template<typename T>
    inquire_file_builder& iostat(T&& v) { iostat_ptr_.bind(v); return *this; }

    // Copy a string value into a fixed-length buffer (space-padded)
    static void _inq_copy(char* buf, int buflen, const std::string& val) {
        if (buf && buflen > 0) {
            size_t copy = std::min((size_t)buflen, val.size());
            std::memcpy(buf, val.c_str(), copy);
            if ((int)copy < buflen)
                std::memset(buf + copy, ' ', buflen - copy);
        }
    }

    // Normalize a file path by resolving ".." and "." segments.
    // realpath() walks each path component (readlink+getcwd per level) —
    // a repeated INQUIRE(FILE=...) on MYSTRAN's per-file open path issued
    // 1200+ readlink syscalls per deck (strace evidence).  A per-thread
    // memo keyed by the raw path absorbs the repetition: the resolved
    // form of a path only changes when the filesystem does, and INQUIRE
    // only uses it to MATCH against open units' normalized names (both
    // sides normalize the same way, so a stale "failed" entry degrades to
    // the lexical fallback — never a wrong match).
    static std::string _norm_path(const std::string& p) {
#ifdef _POSIX_C_SOURCE
        static thread_local std::unordered_map<std::string, std::string> memo;
        auto it = memo.find(p);
        if (it != memo.end()) return it->second;
        char* rp = realpath(p.c_str(), nullptr);
        std::string res = rp ? std::string(rp) : p;
        if (rp) ::free(rp);
        memo.emplace(p, res);
        return res;
#else
        return p;
#endif
    }

    /// Execute the inquire operation and return success status.
    bool exec() {
        if (_executed) return _ok;
        _executed = true;
        bool found = false;
        int unit_num = -1;
        std::string query_path = _norm_path(filename_);
        // Scan all open units to find the one with matching filename
        for (auto& up : units().all_units()) {
            if (up.second.is_open && !up.second.filename.empty()) {
                std::string open_path = _norm_path(up.second.filename);
                if (open_path == query_path) {
                    found = true;
                    unit_num = up.first;
                    break;
                }
            }
        }
        if (!found) {
            // File may exist but not be open
            FILE* f = fopen(filename_.c_str(), "r");
            if (f) { found = true; fclose(f); }
        }
        _ok = found;
        exist_.assign(found);
        opened_.assign(unit_num > 0);
        named_.assign(!filename_.empty());
        number_.assign(unit_num);
        if (name_buf && name_len > 0) {
            std::string nm = filename_;
            size_t copy = std::min((size_t)name_len, nm.size());
            std::memcpy(name_buf, nm.c_str(), copy);
            if ((int)copy < name_len)
                std::memset(name_buf + copy, ' ', name_len - copy);
        }
        if (unit_num > 0) {
            auto& info = units().get_info(unit_num);
            // info.recl is byte-normalized only for UNFORMATTED connections
            // (× RECL unit); FORMATTED RECL is in characters (== bytes) and
            // stored as-is.  INQUIRE(RECL=) must answer in the user's
            // original unit.
            //
            // An INQUIRE by FILE asks about an UNCONNECTED file when no open
            // unit matches — and even when the file is open, the same three
            // answers the unit query gives apply (F2018 12.10.2.26 / N2137):
            // -1 connected to nothing, -2 for STREAM, the field's own
            // ``huge`` for an unbounded FORMATTED SEQUENTIAL connection.
            if (unit_num <= 0 || !info.is_open) {
                recl_.assign(-1);
            } else if (info.is_stream) {
                recl_.assign(-2);
            } else if (!info.is_unformatted && info.is_sequential
                       && info.recl <= 0) {
                recl_.assign(recl_.width() >= 8
                             ? (long long)0x7fffffffffffffffLL - 0x7fffffffLL - 1
                             : (long long)0x7fffffffLL);
            } else {
                recl_.assign(info.recl
                             / (info.is_unformatted
                                ? f2c_unformatted_recl_unit() : 1));
            }
            nextrec_.assign(0);
            // POS=/SIZE= for an OPEN file (round-24 audit, F-8).
            if (pos_.bound()) {
                // Same rule as the unit builder: 0 before any transfer, the
                // transfer offset after it (never 1-based).
                long here = info.fp ? ftell(info.fp) : 0;
                pos_.assign((long long)(here < 0 ? 0 : here));
            }
            if (size_.bound()) {
                // The same sync point as the unit builder's: buffered
                // sequential-UNFORMATTED records are on the program's side
                // of the FILE*, and a SIZE= inquiry must see them.
                units().flush_unf_buf(unit_num);
                long end = 0, cur = info.fp ? ftell(info.fp) : -1;
                if (info.fp && fseek(info.fp, 0, SEEK_END) == 0)
                    end = ftell(info.fp);
                if (cur >= 0) fseek(info.fp, cur, SEEK_SET);
                size_.assign((long long)(end < 0 ? 0 : end));
            }
            // Derive access/sequential/direct from info.access.  Same rules
            // as the unit builder: ACCESS= is the connection's own mode, and
            // a STREAM connection is neither SEQUENTIAL nor DIRECT.
            std::string acc = info.access;
            for (auto& c : acc) c = toupper((unsigned char)c);
            _inq_copy(access_buf, access_len, acc);
            _inq_copy(sequential_buf, sequential_len, (acc == "SEQUENTIAL") ? "YES" : "NO");
            _inq_copy(direct_buf, direct_len, (acc == "DIRECT") ? "YES" : "NO");
            // Derive form/formatted from info.form
            std::string f = info.form;
            for (auto& c : f) c = toupper((unsigned char)c);
            bool is_unformatted = (f == "UNFORMATTED");
            _inq_copy(form_buf, form_len, is_unformatted ? "UNFORMATTED" : "FORMATTED");
            _inq_copy(formatted_buf, formatted_len, is_unformatted ? "NO" : "YES");
            _inq_copy(blank_buf, blank_len, info.blank.empty() ? "NULL" : info.blank);
            // UNFORMATTED= / STREAM= for a CONNECTED file — the connection's
            // own flags, exactly as the unit builder reports them.  Measured
            // on gfortran 15.2: an ACCESS='STREAM' unit inquires STREAM=YES
            // and UNFORMATTED=NO/YES by FORM=.
            _inq_copy(unformatted_buf, unformatted_len,
                      info.is_unformatted ? "YES" : "NO");
            _inq_copy(stream_buf, stream_len, info.is_stream ? "YES" : "NO");
        } else {
            // No unit is connected to this file: it has no record length,
            // and the standard's answer for an unconnected unit is -1
            // (F2018 12.10.2.26 / N2137 — gfortran answers -1 for
            // INQUIRE(FILE=...) on a closed file too).
            recl_.assign(-1);
            nextrec_.assign(0);
            // A file that is not open has no stream position; its SIZE is the
            // on-disk length (0 when the file does not exist), which is what
            // gfortran reports.
            if (pos_.bound()) pos_.assign(0);
            if (size_.bound()) {
                // A file that does not exist has no size: the answer is -1,
                // not 0.  Measured on gfortran 15.2 and ifort 2021.4 —
                // ``INQUIRE(FILE="absent", SIZE=i)`` leaves i at -1, which
                // is also what EXIST= reports about the same path.  An
                // EXISTING but closed file answers its on-disk length, so
                // the two cases are distinguished by whether it opens at
                // all, never by a default.
                long end = -1;
                FILE* f2 = fopen(filename_.c_str(), "rb");
                if (f2) {
                    if (fseek(f2, 0, SEEK_END) == 0) end = ftell(f2);
                    fclose(f2);
                }
                size_.assign((long long)(end < 0 ? -1 : end));
            }
            _inq_copy(form_buf, form_len, "UNDEFINED");
            _inq_copy(access_buf, access_len, "UNDEFINED");
            _inq_copy(direct_buf, direct_len, "NO");
            _inq_copy(sequential_buf, sequential_len, "NO");
            _inq_copy(blank_buf, blank_len, "UNDEFINED");
            _inq_copy(formatted_buf, formatted_len, "UNDEFINED");
            // Measured on gfortran 15.2 for INQUIRE(FILE=...) on a path with
            // no connection (an absent file, or a closed one): both of these
            // answer UNKNOWN, never "NO".
            _inq_copy(unformatted_buf, unformatted_len, "UNKNOWN");
            _inq_copy(stream_buf, stream_len, "UNKNOWN");
        }
        if (iostat_ptr_.is_bound()) {
            iostat_ptr_.assign(0);
        }
        return _ok;
    }

    ~inquire_file_builder() {
        if (!_executed) exec();
    }
};

inline inquire_file_builder inquire_file(const char* filename) {
    return inquire_file_builder(filename);
}
inline inquire_file_builder inquire_file(const std::string& filename) {
    return inquire_file_builder(filename.c_str());
}

inline inquire_file_builder inquire_file(const fstring_view& filename) {
    return inquire_file_builder(filename);
}

// All runtime CHARACTER scalar types (fstring<N>, fstring_view, fstring_dyn,
// substr_proxy<S>, fortran_char, char_component_ref) carry an explicit length
// and may not be NUL-terminated.  Route them through the length-aware path so
// implicit operator const char*() cannot fall through to inquire_file(const
// char*) and read past the declared length.
template<typename S, std::enable_if_t<is_f2c_char_scalar_v<S>, int> = 0>
inline inquire_file_builder inquire_file(const S& s) {
    return inquire_file_builder(
        fstring_view(detail::char_scalar_data(s), detail::char_scalar_len(s)));
}

} // namespace f2c
