// ═══════════════════════════════════════════════════════════════
// alforce runtime — Fortran FORMAT → C++ format conversion
//
// Converts Fortran format specifiers to C printf/scanf format strings.
// Handles: I, F, E, D, A, L, X, /, repeat counts, nested groups.
// ═══════════════════════════════════════════════════════════════
#pragma once
#ifndef F2C_RT_INLINE
#if defined(F2C_RUNTIME_EXTERN) && !defined(F2C_MIXED_BUILD) && !defined(F2C_RUNTIME_IMPL)
#define F2C_RT_EXTERN_DECL 1
#endif
#if defined(F2C_RUNTIME_IMPL)
#define F2C_RT_INLINE
#else
#define F2C_RT_INLINE inline
#endif
#endif
#include <string>
#include <vector>
#include <cstring>
#include <cstdio>
#include <cstdlib>
#include <cmath>
#include <type_traits>
#include <functional>
#include <algorithm>
#include <unordered_map>
#include <mutex>
#include <unistd.h>
#include "f2c_data.h"
#include "part_ref.h"      // part_ref_rows — the derived-array I/O item group
#include "unit_manager.h"

namespace f2c {

// ── Compiler-specific numeric formatting parameters ────────────
// gfortran list-directed REAL*4: 9 significant digits, 17-char field
// ifort   list-directed REAL*4: 7 significant digits, 15-char field
// gfortran list-directed REAL*8: 16 significant digits, 24-char field
// ifort   list-directed REAL*8: 15 significant digits, 24-char field
#if defined(F2C_FC_GFORTRAN)
constexpr int F2C_SIGD_R4 = 9;
constexpr int F2C_SIGD_R8 = 16;
#else
constexpr int F2C_SIGD_R4 = 7;
constexpr int F2C_SIGD_R8 = 15;
#endif

// ── ISO_FORTRAN_ENV IOSTAT codes (F2018 12.11.5) ───────────────
// The values a processor reports for end-of-file / end-of-record.  The
// transpiler emits the VALUE at the use site (src/intrinsics.py
// INTRINSIC_MODULE_CONSTANT_VALUES); this is the single producer-side
// spelling of it, so a program's ``ios == iostat_end`` and
// ``is_iostat_end(ios)`` cannot drift apart.
//
// They live in this header rather than in io.h because BOTH I/O sides
// produce them: the READ paths (io.h) assign ``iostat_end`` rather than a
// bare ``-1``, and the internal-WRITE record-overflow path below assigns
// ``iostat_eor`` rather than a bare ``-2``.  common.h includes write.h
// BEFORE io.h, so a name declared in io.h would not be visible here; io.h
// includes this header instead.
constexpr f2c_i4 iostat_end = -1;
constexpr f2c_i4 iostat_eor = -2;

// ── The positioning-marker encoding ──
//
// ``fortran_format_to_printf`` encodes ``nX`` / ``Tn`` / ``TLn`` / ``TRn`` as
// a marker embedded in the format text: 0x08, the op letter, then the column
// as decimal digits.  The column is resolved at OUTPUT time, so the marker
// has to travel through the format string rather than become literal spaces.
//
// The digits need an explicit END: the character that follows the marker in
// the format text is whatever the source wrote next, and a FORMAT literal may
// begin with a digit.  ``(29X,'6x6 Rigid')`` therefore produced the byte run
// ``R29`` + ``6x6`` with no boundary, which every reader parsed as column 296
// and then lost the literal's first character — the line printed
// ``x6 Rigid``.  Measured on MYSTRAN, where GPWG's
// ``(29X,'6x6 Rigid body mass matrix ...')`` failed 151 benchmark cases.
//
// 0x09 (TAB) is the terminator: it cannot occur in format text (a FORMAT is
// printable source), it is not one of the group/record markers in
// 0x02..0x07, and it is not the 0x01 data-descriptor introducer.
constexpr char _FMT_MARK_END = '\x09';

// Define the IOSTAT= variable of an INTERNAL WRITE (F2018 12.11.4: the
// statement assigns it — 0 when no error condition occurred).
//
// An internal file's record is the CHARACTER variable itself (or the
// substring range), and it cannot grow, so a formatted output LONGER than
// the record is an error condition (F2018 12.6.2.2) and the excess is
// discarded. Both internal-WRITE builders report it through here.
//
// The CODE for that condition is processor-defined, and the two processors
// DISAGREE (both measured on this project's own test harness, i.e. the
// reference build of tests/e2e_single/gap_internal_write_iostat.f90):
//
//   write(s,'(I10)',iostat=ios) 12345   ! s len 3
//   write(s,*,iostat=ios) 12345         ! s len 3
//     gfortran 15.2:   ios = -2  (measured; its end-of-record code, i.e.
//                                 the same value this header names
//                                 iostat_eor)
//     ifort    2021.4: ios = 66  (measured; ifort's own code for this
//                                 condition — it has no ISO_FORTRAN_ENV
//                                 name, so it is spelled as the literal,
//                                 like the read-only-unit codes below)
//
// So this is a compiler-conditional assignment, like the other
// processor-defined IOSTAT codes in this file (read-only unit: 5007 vs 47).
//
// Returns TRUE when the formatted record did not fit the internal file's
// record — the condition whose code it reports (and, under ifort, the
// condition ERR= catches; see internal_overflow_is_error below).
inline bool internal_write_iostat(iostat_var& v, size_t extent, size_t limit) {
    if (extent <= limit) {
        if (v.is_bound()) v.assign(0);
        return false;
    }
#ifdef F2C_COMPILER_IFORT
    if (v.is_bound()) v.assign(66);
#else
    if (v.is_bound()) v.assign(iostat_eor);
#endif
    return true;
}

// Define the IOSTAT= variable of a statement whose FORMAT is malformed — an
// error condition of the I/O statement (F2018 12.11.5), not literal text.
//
// Which formats count is decided once, in fortran_format_to_printf (its
// invalid_out), because that is the one place that knows what a descriptor
// is.  The CODE is processor-defined and the two processors disagree, so it
// is a compiler-conditional assignment like the others in this header:
//
//   gfortran 15.2: 5006  (measured over the whole malformed-format set —
//                         `(foo)`, `(I)`, `(F)`, `(G)`, `(D)`, `(E)`, `(B)`,
//                         `(3X)` with an item, `(0X,I5)`, `(E15.0)`, `(I5.9)`)
//   ifort 2021.4:  61    (the code this runtime already reports for the
//                         descriptor/item type mismatch, see
//                         _sprintf_spec_mismatch)
inline void bad_format_iostat(iostat_var& v) {
#ifdef F2C_COMPILER_IFORT
    if (v.is_bound()) v.assign(61);
#else
    if (v.is_bound()) v.assign(5006);
#endif
}

// Does the reference processor report the internal record overflow as an
// ERROR CONDITION — the class an ERR= specifier transfers control for
// (F2018 12.11.5) — or as an END-OF-RECORD condition?
//
// The two processors DISAGREE, both measured on this project's own test
// harness (the harness flags, gfortran 15.2 and ifort 2021.4):
//
//   write(s,'(I10)',iostat=ios,err=100) 12345   ! s of length 3
//     ifort 2021.4:  control transfers to 100, ios = 66
//     gfortran 15.2: no transfer, ios = -2 (its end-of-record code)
//
// This is the classification half of the same divergence the code above
// spells for IOSTAT=: the statement meets ONE condition and the two
// references file it differently, so a statement with ERR= must branch on
// the reference's own answer.
#ifdef F2C_COMPILER_IFORT
constexpr bool internal_overflow_is_error = true;
#else
constexpr bool internal_overflow_is_error = false;
#endif

// ── Nested I/O depth counter ──
// Fortran (ifort) suppresses I/O from functions called within I/O
// statements. This counter tracks write nesting depth; nested writes
// (depth > 1) are silently suppressed to match ifort behavior.
// NOTE: must be `inline` (C++17), not `static`: the write_builder
// ctor/dtor are inline functions whose COMDAT instance the linker
// binds to one TU, but a `static` (internal-linkage) variable is
// per-TU, so ctor and dtor could touch different copies and the
// depth would leak (nested WRITEs get spuriously suppressed).
inline thread_local int f2c_write_depth = 0;

struct write_builder;  // forward decl for active_batched_write

// The write_builder currently accumulating a batched statement on this
// thread.  When a NESTED write starts (I/O inside a function called from
// a WRITE), the outer batch must be flushed BEFORE the inner write runs —
// otherwise the inner record reaches the file ahead of the outer
// statement's earlier values (write_stmt_1 regression).  Null when no
// batched write is active.
inline thread_local write_builder* active_batched_write = nullptr;

// ── Reusable statement-batch memstream ─────────────────────────
// One persistent open_memstream per thread, shared by every formatted
// WRITE statement: the per-statement open_memstream/fclose pair cost one
// malloc'd FILE + one malloc'd grow buffer per statement (ltrace on a
// small MYSTRAN deck: 3365 open_memstream + 3479 fclose ≈ the entire
// allocation storm).  Rewind (fseeko 0 + truncation via _ms_reset) makes
// the stream reusable; the buffer pointer returned by open_memstream
// stays valid for the process lifetime, growing monotonically.
struct _f2c_batch_memstream {
    FILE* ms = nullptr;
    char* buf = nullptr;
    size_t size = 0;
    bool in_use = false;   // a write_builder currently owns the stream

    FILE* acquire() {
        if (!ms) {
            ms = open_memstream(&buf, &size);
            if (!ms) return nullptr;
        }
        in_use = true;
        rewind(ms);  // position + state back to BOF for the new statement
        return ms;
    }

    // Current content length: fflush updates size/buf in place.
    size_t content_len() {
        fflush(ms);
        return size;
    }

    void release() { in_use = false; }
};

inline thread_local _f2c_batch_memstream _f2c_batch_ms;

// ── Nested-write detection for record advance ──


// ── Fortran list-directed real formatting ─────────────────────
// Matches gfortran's list-directed REAL output format.
// sig_digits: 9 for real(4), 17 for double
// Field width: 17 for real(4), 26 for double
// E exponent digits: 2 for real(4), 3 for double

// ── ifort REAL*4 list-directed formatting ─────────────────────
// Matches ifort's REAL*4 list-directed output exactly.
// How a non-finite value in a numeric edit descriptor is written: not as a
// number at all, but as a right-justified character string — the sign, then
// 'Infinity' if the field holds it, else 'Inf', else asterisks; and NaN,
// always unsigned.  gfortran applies this to EVERY numeric descriptor (E, D,
// G, F, ES, EN), with F using the whole field width and E its d-digit minimum.
// Two code paths must agree on it — the marker formatter (E/D/G/ES/EN) and
// the printf conversion path (F) — so the rule lives here once (round-26
// follow-ups R26-10/R26-11).
//
// NaN ignores its sign bit on purpose: glibc prints "-nan" when it is set,
// a sign gfortran never emits.
std::string fortran_nonfinite_text(double val, int width);
#if !defined(F2C_RT_EXTERN_DECL)
F2C_RT_INLINE std::string fortran_nonfinite_text(double val, int width) {
    if (std::isnan(val)) {
        if (width < 3) return std::string(width, '*');
        return std::string(width - 3, ' ') + "NaN";
    }
    const char* sign = (val < 0) ? "-" : "";
    for (const char* txt : { "Infinity", "Inf" }) {
        std::string s = std::string(sign) + txt;
        if (static_cast<int>(s.size()) <= width)
            return std::string(width - s.size(), ' ') + s;
    }
    return std::string(width, '*');
}
#endif

// Uses 7 significant digits, 1P scale for E format, 15-char field.
std::string fortran_list_real_r4(double val);
#if !defined(F2C_RT_EXTERN_DECL)
F2C_RT_INLINE std::string fortran_list_real_r4(double val) {
    constexpr int FieldWidth = 15;
    constexpr int SigDigits = 7;
    double absv = std::fabs(val);

    // NaN and infinity are written as right-justified character strings, not
    // numbers — the same rule every numeric edit descriptor uses.  Without
    // the infinity arm this function fell through to the exponent split
    // below, where "%.*e" on an infinity yields "inf" with no 'e' at all and
    // the std::stoi that reads the exponent threw std::invalid_argument out
    // of the WRITE, aborting the program (round-26 follow-up, R26-12).
    if (std::isnan(val) || std::isinf(val))
        return fortran_nonfinite_text(val, FieldWidth);

    if (absv == 0.0) {
        // Zero: E format "0.0000000E+00" (15 chars incl 2 leading spaces)
        std::string mantissa = "0." + std::string(SigDigits, '0');
        // Determine exponent part: "E+00" or "E-00"
        std::string result = mantissa + "E+00";
        if (static_cast<int>(result.size()) + 2 < FieldWidth) {
            result = std::string(FieldWidth - 2 - result.size(), ' ') + result;
        }
        return std::string(2, ' ') + result;
    }

    // ifort REAL*4 threshold: E for |val|<0.1 or |val|>=10^7
    constexpr double hi_thresh = 1.0e7;
    bool use_e = (absv < 0.1) || (absv >= hi_thresh);

    if (use_e) {
        // E format with 1P scale: SigDigits digits after decimal.
        // snprintf %e already gives 1P format (1.ddddddde±ee).
        char fmt_buf[80];
        std::snprintf(fmt_buf, sizeof(fmt_buf), "%.*e", SigDigits, val);
        std::string e_str(fmt_buf);  // e.g. "1.2345678e-30"

        // Split mantissa and exponent at 'e'
        auto epos = e_str.find('e');
        std::string mant_str = e_str.substr(0, epos);
        int e_val = std::stoi(e_str.substr(epos + 1));

        // Ensure exactly SigDigits digits after decimal point
        auto dotpos = mant_str.find('.');
        if (dotpos != std::string::npos) {
            std::string before_dot = mant_str.substr(0, dotpos);
            std::string after_dot = mant_str.substr(dotpos + 1);
            if (after_dot.size() > static_cast<size_t>(SigDigits)) {
                after_dot = after_dot.substr(0, SigDigits);
            } else {
                while (after_dot.size() < static_cast<size_t>(SigDigits))
                    after_dot += '0';
            }
            mant_str = before_dot + "." + after_dot;
        }

        // Build exponent string: sign + at least 2 digits
        char exp_buf[16];
        if (e_val < 0) {
            std::snprintf(exp_buf, sizeof(exp_buf), "-%02d", -e_val);
        } else {
            std::snprintf(exp_buf, sizeof(exp_buf), "+%02d", e_val);
        }

        std::string result = mant_str + "E" + exp_buf;
        // Pad content to FieldWidth - 2 (reserve 2 leading separator spaces)
        if (static_cast<int>(result.size()) + 2 < FieldWidth) {
            result = std::string(FieldWidth - 2 - result.size(), ' ') + result;
        }
        return std::string(2, ' ') + result;
    }

    // F format: exactly SigDigits significant digits
    if (absv < 1.0) {
        char buf[64];
        std::snprintf(buf, sizeof(buf), "%.*f", SigDigits, val);
        std::string s(buf);
        // "0." + SigDigits digits = 2 + SigDigits chars
        size_t sig_len = SigDigits + 2;
        if (val < 0) sig_len += 1;
        s = s.substr(0, std::min<size_t>(sig_len, s.size()));
        while (static_cast<int>(s.size()) < static_cast<int>(sig_len)) s += '0';
        // Format: 2 leading spaces + s + trailing spaces = FieldWidth
        int trailing = FieldWidth - 2 - static_cast<int>(s.size());
        if (trailing < 0) trailing = 0;
        return std::string(2, ' ') + s + std::string(trailing, ' ');
    } else {
        int num_int_digits = static_cast<int>(std::floor(std::log10(absv))) + 1;
        int dec_places = std::max(0, SigDigits - num_int_digits);
        char buf[64];
        std::snprintf(buf, sizeof(buf), "%.*f", dec_places, val);
        std::string s(buf);
        if (dec_places == 0 && s.find('.') == std::string::npos) s += '.';
        // Content: exactly SigDigits significant digits
        int num_part_len = SigDigits + 1;
        if (val < 0) num_part_len += 1;
        if (static_cast<int>(s.size()) > num_part_len) {
            s = s.substr(0, num_part_len);
        } else {
            while (static_cast<int>(s.size()) < num_part_len) s += '0';
        }
        // Format: 3 leading spaces + s + 4 trailing spaces = FieldWidth
        int content_plus_trailing = FieldWidth - 3;
        int trailing = content_plus_trailing - static_cast<int>(s.size());
        if (trailing < 0) trailing = 0;
        return std::string(3, ' ') + s + std::string(trailing, ' ');
    }
}
#endif

template<int SigDigits = 9>
inline std::string fortran_list_real(double val) {
    // ifort -r8: doubles get 24-char fields (2 leading spaces + 22-char value);
    //            -r4: singles get 17-char fields
    // Field width: gfortran REAL*4=17, REAL*8=26, REAL*16=46
    //               ifort   REAL*4=15, REAL*8=24, COMPLEX*32=44
#if defined(F2C_FC_GFORTRAN)
    constexpr int FieldWidth = (SigDigits == 9) ? 17 : (SigDigits > 30) ? 46 : 26;
#else
    constexpr int FieldWidth = (SigDigits == 9) ? 17 : 24;
#endif
    constexpr int ExpDigits = (SigDigits == 9) ? 2 : 3;
    // The number of SIGNIFICANT digits gfortran prints, as opposed to
    // ``SigDigits`` (which is the count of digits AFTER the decimal point in
    // the E branch, and is one less for REAL*8/REAL*16).  Every branch below
    // wants the significant-digit count: an E-format mantissa has one digit
    // before the point, so it needs ``Sig - 1`` decimals, while the F format
    // needs ``Sig`` significant digits overall (round-26 follow-up, R26-14).
    constexpr int Sig = (SigDigits > 9) ? SigDigits + 1 : SigDigits;
    char buf[64];
    double absv = std::fabs(val);

    // NaN and infinity as character strings — see fortran_nonfinite_text and
    // the note in fortran_list_real_r4 (round-26 follow-up, R26-12).
    if (std::isnan(val) || std::isinf(val))
        return fortran_nonfinite_text(val, FieldWidth);

    if (absv == 0.0) {
        // gfortran: use F format for zero (e.g. "  0.00000000    " for REAL*4)
        // ifort:   use E format for zero (e.g. "  0.000000000E+00")
#if defined(F2C_FC_GFORTRAN)
        // Zero is an E-format mantissa without its exponent: ``Sig - 1``
        // decimals.  The SIGN IS PART OF THE VALUE — a negative zero is a
        // distinct bit pattern and gfortran prints its minus sign, so this
        // must read the sign bit rather than compare ``val < 0`` (which is
        // false for -0.0).  The leading count is one less for a negative
        // value so the digits still end in the same column.
        std::snprintf(buf, sizeof(buf), "%.*f", Sig - 1, 0.0);
        std::string s(buf);
        const bool neg = std::signbit(val);
        s = std::string(neg ? 2 : 3, ' ') + (neg ? "-" : "") + s;
        if (static_cast<int>(s.size()) < FieldWidth) {
            s += std::string(FieldWidth - s.size(), ' ');
        }
        return s;
#else
        // ifort: E format for zero
        std::string mantissa = "0." + std::string(SigDigits, '0');
        char exp_buf[16];
        std::snprintf(exp_buf, sizeof(exp_buf), "E+%0*d", ExpDigits, 0);
        std::string result = mantissa + exp_buf;
        if (static_cast<int>(result.size()) < FieldWidth) {
            result = std::string(FieldWidth - result.size(), ' ') + result;
        }
        return result;
#endif
    }

    // E/F threshold: gfortran allows F format up to 10^(SigDigits+1) for
    // REAL*8/REAL*16 (SigDigits>9), same as ifort (10^SigDigits) for REAL*4.
#if defined(F2C_FC_GFORTRAN)
    double hi_thresh;
    if constexpr (SigDigits > 9) {
        hi_thresh = std::pow(10.0, SigDigits + 1);
    } else {
        hi_thresh = std::pow(10.0, SigDigits);
    }
#else
    double hi_thresh = std::pow(10.0, SigDigits);
#endif
    // gfortran: use F format for exactly 0.0 (not E), matching list-directed output
    bool use_e = (absv > 0 && absv < 0.1) || (absv >= hi_thresh);

    if (use_e) {
        // E format: use snprintf %e (handles subnormal values correctly
        // where pow(10.0, large_negative) loses precision).
        // ``Sig - 1`` decimals: the mantissa already carries one digit before
        // the point, so this yields exactly ``Sig`` significant digits —
        // gfortran's count for both REAL*4 (9) and REAL*8 (17).  Using
        // ``SigDigits`` here gave REAL*4 one digit too many (R26-14).
        char fmt_buf[80];
        std::snprintf(fmt_buf, sizeof(fmt_buf), "%.*e", Sig - 1, val);
        std::string e_str(fmt_buf);  // e.g. "6.0770074438473325e-322"

        // Split mantissa and exponent at 'e'
        auto epos = e_str.find('e');
        std::string mant_str = e_str.substr(0, epos);
        int e_val = std::stoi(e_str.substr(epos + 1));

        // Re-format exponent: always show sign, at least ExpDigits digits
        char exp_buf[16];
        if (e_val < 0) {
            std::snprintf(exp_buf, sizeof(exp_buf), "-%0*d", ExpDigits, -e_val);
        } else {
            std::snprintf(exp_buf, sizeof(exp_buf), "+%0*d", ExpDigits, e_val);
        }

        std::string result = mant_str + "E" + exp_buf;
        if (static_cast<int>(result.size()) < FieldWidth) {
            result = std::string(FieldWidth - result.size(), ' ') + result;
        }
        return result;

    } else {
        // F format: exactly Sig significant digits (Sig = 9 for REAL*4, 17
        // for REAL*8 — see its definition above).
        if (absv < 1.0) {
            std::snprintf(buf, sizeof(buf), "%.*f", Sig, val);
            std::string s(buf);
            // A value below 1 has one leading zero digit ("0."), so the total
            // text length is 2 (the "0.") plus Sig fraction digits.  The
            // negated copy of it needs one more char for the sign.
            size_t sig_len = Sig + 2;
            if (val < 0) sig_len += 1;  // account for leading '-'
            s = s.substr(0, std::min<size_t>(sig_len, s.size()));
            while (static_cast<int>(s.size()) < static_cast<int>(sig_len)) s += '0';
            int leading = 2;
            int trailing = FieldWidth - leading - static_cast<int>(s.size());
            if (trailing < 0) trailing = 0;
            return std::string(leading, ' ') + s + std::string(trailing, ' ');
        } else {
            int num_int_digits = static_cast<int>(std::floor(std::log10(absv))) + 1;
            // gfortran F-format: REAL*8/REAL*16 show SigDigits+1 significant digits,
            // REAL*4 shows exactly SigDigits (same as ifort).
            int dec_places, num_part_len;
#if defined(F2C_FC_GFORTRAN)
            if constexpr (SigDigits > 9) {
                dec_places = std::max(0, SigDigits + 1 - num_int_digits);
                num_part_len = num_int_digits + 1 + dec_places;
            } else {
                dec_places = std::max(0, SigDigits - num_int_digits);
                num_part_len = SigDigits + 1;
            }
#else
            dec_places = std::max(0, SigDigits - num_int_digits);
            num_part_len = SigDigits + 1;
#endif
            std::snprintf(buf, sizeof(buf), "%.*f", dec_places, val);
            std::string s(buf);
            if (dec_places == 0 && s.find('.') == std::string::npos) {
                // gfortran REAL*8/REAL*16: show ".0" when integer digits <= SigDigits.
                // REAL*4: just "." (same as ifort).
#if defined(F2C_FC_GFORTRAN)
                if constexpr (SigDigits > 9) {
                    if (num_int_digits <= SigDigits) s += ".0";
                    else s += '.';
                } else
#endif
                { s += '.'; }
            }
            // Account for negative sign: -7.40000010 is 11 chars (not 10)
            if (val < 0) num_part_len += 1;
            if (static_cast<int>(s.size()) > num_part_len) {
                s = s.substr(0, num_part_len);
            } else {
                while (static_cast<int>(s.size()) < num_part_len) s += '0';
            }
            int leading = 3;
            int trailing = FieldWidth - leading - num_part_len;
            if (trailing < 0) trailing = 0;
            return std::string(leading, ' ') + s + std::string(trailing, ' ');
        }
    }
}

// ── Long-double list-directed format (for COMPLEX*32) ──────────
// Matches ifort's complex*32 list-directed output format (~33 significant digits)
std::string fortran_list_real_ld(long double val);
#if !defined(F2C_RT_EXTERN_DECL)
F2C_RT_INLINE std::string fortran_list_real_ld(long double val) {
    constexpr int SigDigits = 36;
    constexpr int FieldWidth = 49;
    constexpr int ExpDigits = 4;
    char buf[128];
    long double absv = fabsl(val);

    // NaN and infinity as character strings — see fortran_nonfinite_text and
    // the note in fortran_list_real_r4 (round-26 follow-up, R26-12).
    if (std::isnan(val) || std::isinf(val))
        return fortran_nonfinite_text(static_cast<double>(val), FieldWidth);

    if (absv == 0.0L) {
        std::string s = "0." + std::string(SigDigits - 1, '0');
        int leading = 3;
        int trailing = FieldWidth - leading - static_cast<int>(s.size());
        if (trailing < 0) trailing = 0;
        return std::string(leading, ' ') + s + std::string(trailing, ' ');
    }

    long double hi_thresh = powl(10.0L, SigDigits);
    bool use_e = (absv < 0.1L) || (absv >= hi_thresh);

    if (use_e) {
        char fmt_buf[80];
        std::snprintf(fmt_buf, sizeof(fmt_buf), "%.*Le", SigDigits - 1, val);
        std::string e_str(fmt_buf);
        auto epos = e_str.find('e');
        std::string mant_str = e_str.substr(0, epos);
        int e_val = std::stoi(e_str.substr(epos + 1));
        char exp_buf[16];
        if (e_val < 0) {
            std::snprintf(exp_buf, sizeof(exp_buf), "-%0*d", ExpDigits, -e_val);
        } else {
            std::snprintf(exp_buf, sizeof(exp_buf), "+%0*d", ExpDigits, e_val);
        }
        std::string result = mant_str + "E" + exp_buf;
        if (static_cast<int>(result.size()) < FieldWidth) {
            result = std::string(FieldWidth - result.size(), ' ') + result;
        }
        return result;
    } else {
        if (absv < 1.0L) {
            std::snprintf(buf, sizeof(buf), "%.*Lf", SigDigits, val);
            std::string s(buf);
            size_t sig_len = SigDigits + 2;
            if (val < 0) sig_len += 1;
            s = s.substr(0, std::min<size_t>(sig_len, s.size()));
            while (static_cast<int>(s.size()) < static_cast<int>(sig_len)) s += '0';
            int leading = 2;
            int trailing = FieldWidth - leading - static_cast<int>(s.size());
            if (trailing < 0) trailing = 0;
            return std::string(leading, ' ') + s + std::string(trailing, ' ');
        } else {
            int num_int_digits = static_cast<int>(std::floor(std::log10(absv))) + 1;
            int dec_places = std::max(0, SigDigits - num_int_digits);
            std::snprintf(buf, sizeof(buf), "%.*Lf", dec_places, val);
            std::string s(buf);
            if (dec_places == 0 && s.find('.') == std::string::npos) s += '.';
            int num_part_len = SigDigits + 1;
            if (val < 0) num_part_len += 1;
            if (static_cast<int>(s.size()) > num_part_len) {
                s = s.substr(0, num_part_len);
            } else {
                while (static_cast<int>(s.size()) < num_part_len) s += '0';
            }
            int leading = 3;
            int trailing = FieldWidth - leading - num_part_len;
            if (trailing < 0) trailing = 0;
            return std::string(leading, ' ') + s + std::string(trailing, ' ');
        }
    }
}
#endif

// ── List-directed COMPLEX field (gfortran) ─────────────────────
//
// A complex item is ONE field holding "(re,im)".  libgfortran's write_complex
// builds it as `width = 2 * f.u.real.w + 3` and right-justifies the two
// components in it (`lblanks = width - len1 - len2 - 3`), and it formats the
// components with `g0_no_blanks` set.  That flag changes one thing: a
// non-finite component takes build_infnan_string's 3/4-character branch, so it
// is spelled "Inf"/"-Inf"/"NaN" — NOT the "Infinity" a standalone real gets in
// its 26-character field.
//
// `f.u.real.w` (set_fnode_default) is the component's list-directed field MINUS
// the leading separator: 16 for REAL*4 and 25 for REAL*8, whose list fields
// below are 17 and 26.  So the whole item is 2*17+1 = 35 columns for a
// complex(4) and 2*26+1 = 53 for a complex(8) — plus the list separator, which
// the caller writes.
//
// NOT under a compiler guard: these are pure text helpers, and a translation
// unit that builds without F2C_FC_GFORTRAN still instantiates the template
// that calls them (tests/runtime/*.cpp build that way).
inline std::string _list_blanks_trim(const std::string& s) {
    size_t b = s.find_first_not_of(' ');
    if (b == std::string::npos) return std::string();
    size_t e = s.find_last_not_of(' ');
    return s.substr(b, e - b + 1);
}
// A list-directed COMPLEX component that is not a number: the blank-suppressed
// spelling the field uses (see above).
inline const char* _list_complex_nonfinite(double v) {
    if (std::isnan(v)) return "NaN";
    return v < 0 ? "-Inf" : "Inf";
}
// Build the item from the components' list-directed field texts.
std::string fortran_list_complex_field(const std::string& rs_field,
                                       const std::string& is_field,
                                       int comp_width);
#if !defined(F2C_RT_EXTERN_DECL)
F2C_RT_INLINE std::string fortran_list_complex_field(const std::string& rs_field,
                                                     const std::string& is_field,
                                                     int comp_width) {
    std::string rs = _list_blanks_trim(rs_field);
    std::string is = _list_blanks_trim(is_field);
    int lblanks = 2 * comp_width - static_cast<int>(rs.size())
                                 - static_cast<int>(is.size());
    if (lblanks < 0) lblanks = 0;
    return std::string((size_t)lblanks, ' ') + "(" + rs + "," + is + ")";
}
#endif

// ── A legacy Hollerith FORMAT held in a numeric object ─────────
//
// `FMT=` may name a non-CHARACTER item under the long-standing Hollerith
// extension (gfortran warns "Non-character in FORMAT tag" and accepts it):
// the item's BYTES are the format text.  For an ARRAY ELEMENT the text does
// not stop at the element — gfortran hands the runtime the bytes from that
// element to the END of the array (trans-io.cc's
// gfc_convert_array_to_string: `(extent_of_last_dim * stride - flat_index)
// * elt_size`), which is what makes
//
//     integer :: b(1,3)
//     b(1,2) = 4H (8I ;  b(1,3) = 2H4) ;  write(t, fmt=b(1,2)) ...
//
// a valid "(8I4)" format (measured: gap_dg_hollerith6).  Taking only
// `sizeof(element)` left the text "(8I" — an incomplete format.
//
// Contiguous storage is the case this models, and `data()`/`capacity()` are
// its statement; the offset is measured in the array's own element units so
// it does not depend on the element type.
template<typename Arr, typename Elm>
inline std::string hollerith_format_text(const Arr& arr, const Elm& elm) {
    const char* p = reinterpret_cast<const char*>(&elm);
    const char* base = reinterpret_cast<const char*>(arr.data());
    ptrdiff_t off = (base && p >= base) ? (p - base) / (ptrdiff_t)sizeof(Elm) : 0;
    ptrdiff_t n = (ptrdiff_t)arr.capacity() - off;
    if (n < 1) n = 1;
    return std::string(p, (size_t)n * sizeof(Elm));
}

// ── Is this significand's leading zero droppable? ──
//
// The compact form of an overflowing numeric field removes the '0'
// immediately before the decimal point — but ONLY when that zero is a
// leading zero carrying no information, i.e. the integer part is exactly
// "0" (or "-0").  A single-character test on s[dot-1] is NOT enough: it is
// also true for "10.00", where dropping the '0' yields "1.00" — a
// different NUMBER, not a narrower spelling of the same one.  That was a
// real defect (G8.4 on 9.99995 printed "1.00" where gfortran fills the
// field with asterisks).
inline bool _leading_zero_droppable(const std::string& s, size_t dot) {
    if (dot == 0) return false;
    if (s[dot - 1] != '0') return false;
    // Integer part must be just that zero (optionally signed).
    size_t start = (s[0] == '-' || s[0] == '+') ? 1 : 0;
    if (dot - start != 1) return false;
    // Dropping it must leave a FRACTION, not a bare point: the compact form
    // exists to carry the digits, so "0." (d == 0, nothing after the point)
    // has nothing to carry and gfortran asterisk-fills instead.
    //
    // Measured on 0.0D0 with G's F field width fw = w-4::
    //
    //     G6.1 fw=2  "0."   fits as-is        G5.1 fw=1  "*****" (NOT ".")
    //     G8.4 fw=4  ".000" compact           G7.4 fw=3  "*******"
    //
    // The old rule returned true here and emitted a lone "." for G5.1: a
    // field holding nothing but a decimal point.  Found by the format
    // matrix once its width lattice reached below 8 (the narrow widths that
    // the F/G overflow ladder lives in).
    return dot + 1 < s.size();
}

// ── Fortran E/D format ──────────────────────────────────────────
// Formats a value using Fortran E-format convention:
// mantissa has 0 before decimal: 0.ddd×10^exp
// exp_char: 'E' for E format, 'D' for D format
// width: total field width, decimals: digits after decimal
// scale_factor: P scale factor (kP: multiply mantissa by 10^k, reduce exponent by k)
// exp_digits: the Ee of an Ew.d Ee / ES..Ee / EN..Ee descriptor (0 = not
//   given).  When given the exponent carries EXACTLY e digits; an exponent
//   that does not fit in e digits makes the whole field asterisks (measured
//   on gfortran 15.2: E12.4E1 on 1.23e20 -> 12 asterisks, E12.3E3 on 1e30
//   -> "  0.100E+031", 1PE5.0E1 on 1e-4 -> "1.E-4").
std::string fortran_e_format(double val, int width, int decimals, char exp_char,
                             int scale_factor = 0, int exp_digits = 0);
#if !defined(F2C_RT_EXTERN_DECL)
F2C_RT_INLINE std::string fortran_e_format(double val, int width, int decimals, char exp_char,
                                           int scale_factor, int exp_digits) {
    char buf[256];
    double absv = std::fabs(val);

    // Handle NaN before any scale-factor logic: gfortran ignores the P scale
    // factor (including its overflow rule) for NaN and prints right-justified
    // "NaN" (no sign, even for negative NaN); fields narrower than 3 get
    // asterisks.  Same convention as the list-directed formatters above.
    // NaN and infinity are edited as character strings, not numbers — see
    // fortran_nonfinite_text.  Without this the significand extraction below
    // printed whatever libc's "%.*e" makes of an infinity ("0.infE+01"), and
    // G's E branch inherited it (round-26 follow-up, R26-10).
    if (std::isnan(val) || std::isinf(val))
        return fortran_nonfinite_text(val, width);

    // Check for scale factor overflow BEFORE handling zero:
    // positive P >= d+2, negative |P| >= d (ifort uses |P| >= d for negative)
    if (scale_factor >= decimals + 2) return std::string(width, '*');
    if (scale_factor < 0 && (-scale_factor) >= decimals) return std::string(width, '*');

    // Handle zero
    if (absv == 0.0) {
        // Build "0.D+00" style with proper decimal count.
        // gfortran (-fsign-zero default) preserves the sign bit of negative
        // zero in E/D formatted output ("-0.00000000D+00"); ifort drops it.
        // fabs()==0.0 cannot distinguish -0.0 from +0.0, so check signbit.
#if defined(F2C_FC_GFORTRAN)
        bool neg_zero = std::signbit(val);
#else
        bool neg_zero = false;
#endif
        // kP moves the decimal point on zero too: max(1, k) zeros before it
        // and d + 1 - max(1, k) after, with exponent +00 throughout (2PE12.4
        // on 0.0 is "00.000E+00", -1PE12.4 is "0.0000E+00").
        //
        // ifort ignores the scale factor for a zero (2PE8.2 on 0.0 is
        // "0.00E+00" where gfortran gives "00.0E+00").  Measured across the
        // whole kPE lattice on both compilers; the difference is only visible
        // for k >= 2, because max(1, k) is 1 either way below that.
        int before;
#if defined(F2C_FC_GFORTRAN)
        before = scale_factor > 1 ? scale_factor : 1;
#else
        before = 1;
#endif
        int after = decimals + 1 - before;
        if (after < 0) after = 0;
        // The exponent of a zero is +00 unless the descriptor gave Ee, in
        // which case it carries exactly e digits (measured: 1PE5.0E1 on 0.0
        // prints "0.E+0", E9.2E2 prints " 0.00E+00").
        std::string zexp;
        if (exp_digits > 0) {
            std::string zd = "0";
            if (static_cast<int>(zd.size()) < exp_digits)
                zd.insert(0, exp_digits - zd.size(), '0');
            zexp = std::string(1, exp_char) + "+" + zd;
        } else {
            zexp = std::string(1, exp_char) + "+00";
        }
        std::string s = std::string(neg_zero ? "-" : "")
                        + std::string(before, '0') + "."
                        + std::string(after, '0')
                        + zexp;
        if (static_cast<int>(s.size()) <= width) {
            int pad = width - static_cast<int>(s.size());
            if (pad > 0) s.insert(0, pad, ' ');
            return s;
        }
        // Standard format overflows.  Try the compact form without the
        // leading zero — gfortran drops it only for the "0.xxx" shapes, so a
        // kP >= 1 significand goes straight to asterisks.
        //
        // The test is the SCALE FACTOR, not ``before``: ``before`` is
        // max(1, k), which is 1 for every k <= 1, so testing it let k=1 (and
        // the ES/EN paths, which are fed scale 1) take a compact form
        // gfortran never produces (ES9.4 on 0.0 -> ".0000E+00" against
        // gfortran's "*********").  A leading zero exists only when the
        // significand is "0.ddd", i.e. k <= 0.
        //
        // ifort is the opposite: it drops the leading zero whenever that
        // makes the field fit, whatever the scale factor.  Measured, zero in
        // ES9.4 / 1PE9.4 / 2PE9.4: ifort prints the compact form where
        // gfortran asterisk-fills.
#if defined(F2C_FC_GFORTRAN)
        const bool compact_ok = (scale_factor <= 0);
#else
        const bool compact_ok = true;
#endif
        if (decimals > 0 && compact_ok) {
            std::snprintf(buf, sizeof(buf), "%s.%0*d",
                          neg_zero ? "-" : "", decimals, 0);
            std::string cs = std::string(buf) + zexp;
            if (static_cast<int>(cs.size()) <= width) {
                int pad = width - static_cast<int>(cs.size());
                if (pad > 0) cs = std::string(pad, ' ') + cs;
                return cs;
            }
        }
        return std::string(width, '*');
    }

    // Work from the value's own digits.  The C library's `%.*e` rounds to the
    // requested number of SIGNIFICANT digits, correctly and in decimal
    // exponent space: no pow() is involved, so the ends of the exponent range
    // behave.  (The previous code built the mantissa as val / pow(10, e+1) and
    // printed THAT with "%.*f" — the division moved the rounding off the
    // midpoint of the value, and pow() overflowed to inf near 1e308 and
    // underflowed at the denormals, collapsing the mantissa to 0.5 or 0.0.
    // Round-26 audit R26-9.)
    //
    // The significand is presented in d+1 character positions: max(1, k)
    // digits before the decimal point and d+1-max(1, k) after it, rounded at
    // the last of them — the kP decimal-point shift of 13.7.2.3.2.  So the
    // number of SIGNIFICANT digits is d for k == 0, d+k for k < 0, and d+1 for
    // k >= 1; the exponent carried is that of the rounded significand minus k.
    long n_sig = static_cast<long>(decimals)
                 + (scale_factor < 1 ? scale_factor : 1);
    if (n_sig < 1) n_sig = 1;
    // A significand can never be PRINTED wider than its field, so a digit
    // count beyond the field can only ever mean "does not fit" — which the
    // overflow rules below answer with asterisks.  Clamping at the width
    // (rather than at an arbitrary 100) is what keeps the buffer bounded
    // while still honouring a legal wide descriptor: `(E199.192)` needs 192
    // significant digits, and the old cap of 100 printed a 93-column-short
    // field (gap_dg_edit_real_1, which checks both ends of the field).
    if (n_sig > width + 2) n_sig = width + 2;

    // `%.*e` writes n_sig digits, a sign, a point and an exponent — under
    // 32 bytes beyond the digits.  The stack buffer covers every field up to
    // ~220 columns; a wider descriptor gets a heap buffer for this call only.
    std::string _wide_buf;
    char* _sbuf = buf;
    size_t _sbuflen = sizeof(buf);
    if (static_cast<size_t>(n_sig) + 32 > sizeof(buf)) {
        _wide_buf.assign(static_cast<size_t>(n_sig) + 32, '\0');
        _sbuf = &_wide_buf[0];
        _sbuflen = _wide_buf.size();
    }
    std::snprintf(_sbuf, _sbuflen, "%.*e", static_cast<int>(n_sig) - 1, val);

    std::string es(_sbuf);
    size_t epos = es.find('e');
    int e10 = std::atoi(es.c_str() + epos + 1);
    std::string digits = es.substr(0, epos);
    std::string sign;
    if (!digits.empty() && (digits[0] == '-' || digits[0] == '+')) {
        if (digits[0] == '-') sign = "-";
        digits.erase(0, 1);
    }
    size_t dpos = digits.find('.');
    if (dpos != std::string::npos) digits.erase(dpos, 1);   // exactly n_sig digits

    int e_val = e10 + 1 - scale_factor;

    // Place the decimal point k places right of the leading digit.
    std::string mant_str;
    if (scale_factor > 0) {
        int before = scale_factor;
        if (before > static_cast<int>(digits.size()))
            digits.append(before - digits.size(), '0');
        mant_str = sign + digits.substr(0, before) + "." + digits.substr(before);
    } else {
        mant_str = sign + "0." + std::string(-scale_factor, '0') + digits;
    }

    // Build exponent string. When |e_val| >= 100, drop exp_char and use 3-digit exponent.
    const bool large_exp = (e_val >= 100 || e_val <= -100);
    char exp_buf[16];
    std::string exp_result;
    if (exp_digits > 0) {
        // Ew.dEe: exactly e digits, always with the letter.  An exponent
        // that needs more digits than that is an overflow of the EXPONENT,
        // which gfortran answers with the whole field of asterisks (the
        // compact significand form is not tried — there is nothing to drop).
        int mag = e_val < 0 ? -e_val : e_val;
        int need = 1;
        for (int m = mag; m >= 10; m /= 10) need++;
        if (need > exp_digits) return std::string(width, '*');
        std::string md = std::to_string(mag);
        if (static_cast<int>(md.size()) < exp_digits)
            md.insert(0, exp_digits - md.size(), '0');
        exp_result = std::string(1, exp_char) + (e_val < 0 ? "-" : "+") + md;
    } else if (large_exp) {
        if (e_val < 0) std::snprintf(exp_buf, sizeof(exp_buf), "-%03d", -e_val);
        else std::snprintf(exp_buf, sizeof(exp_buf), "+%03d", e_val);
        exp_result = exp_buf; // no exp_char
    } else {
        if (e_val < 0) std::snprintf(exp_buf, sizeof(exp_buf), "-%02d", -e_val);
        else std::snprintf(exp_buf, sizeof(exp_buf), "+%02d", e_val);
        exp_result = std::string(1, exp_char) + exp_buf;
    }

    // Build standard result: mant_str + exp_result
    std::string result = mant_str + exp_result;
    if (static_cast<int>(result.size()) <= width) {
        if (static_cast<int>(result.size()) < width)
            result = std::string(width - result.size(), ' ') + result;
        return result;
    }

    // Standard format overflows. Try compact format: drop leading zero before decimal.
    // e.g. "0.123" -> ".123", "-0.123" -> "-.123"
    //
    // SAME criterion as the zero branch above, and for the same reason:
    // ``mant_str[dot_pos-1] == '0'`` is also true for "10.000" (k=2), where
    // that '0' is a SIGNIFICANT digit rather than a droppable leading zero —
    // so 2PE9.4 on 100.0 compacted to "1.000E+01" where gfortran fills
    // asterisks.  A leading zero exists only for the "0.ddd" shapes, i.e.
    // k <= 0.
    auto dot_pos = mant_str.find('.');
    if (dot_pos != std::string::npos && _leading_zero_droppable(mant_str, dot_pos)
            && scale_factor <= 0) {
        // Remove the '0' immediately before the decimal point
        std::string compact_mant = mant_str.substr(0, dot_pos - 1) + mant_str.substr(dot_pos);
        std::string compact_result = compact_mant + exp_result;
        if (static_cast<int>(compact_result.size()) <= width) {
            if (static_cast<int>(compact_result.size()) < width)
                compact_result = std::string(width - compact_result.size(), ' ') + compact_result;
            return compact_result;
        }
    }

    return std::string(width, '*');
}
#endif

// ── Fortran EN format: engineering notation (F2018 13.7.2.3.3) ──
//
// The exponent is the largest multiple of 3 not exceeding the value's
// decimal exponent, so the significand's integer part carries 1, 2 or 3
// digits and there are exactly `d` digits after the point::
//
//     EN12.4 on 12.345   -> " 12.3450E+00"
//     EN15.4 on 12.345   -> "    12.3450E+00"
//     EN8.1  on 12.345   -> "12.3E+00"
//
// This is NOT scaled E.  The marker path used to feed EN to
// fortran_e_format with scale 1 (i.e. as ES), which prints "1.2345E+01".
//
// Framing matches fortran_e_format: exponent "%c+nn" with the letter, a
// 3-digit exponent without the letter when |e| >= 100, right-justified in
// w, the compact form when the significand's leading zero is droppable,
// and asterisks when nothing fits.
std::string fortran_en_format(double val, int width, int decimals);
#if !defined(F2C_RT_EXTERN_DECL)
F2C_RT_INLINE std::string fortran_en_format(double val, int width, int decimals) {
    if (std::isnan(val) || std::isinf(val))
        return fortran_nonfinite_text(val, width);
    if (decimals < 0) decimals = 0;

    char buf[512];
    // Work from `%.*e` so the rounding is the C library's — correctly
    // rounded in decimal exponent space, with no pow() to overflow at the
    // ends of the range (the same reason fortran_e_format was rewritten;
    // round-26 audit R26-9).
    const double absv = std::fabs(val);
    int e3 = 0;
    if (absv != 0.0) {
        // `%.*e` rounds to `decimals` SIGNIFICANT digits and reports the
        // rounded exponent itself, so a carry into a new decade (9.99995 with
        // d=4 -> "1.0000e+01") is already reflected in the exponent it
        // prints.  No separate carry detection and no pow(): reading the
        // library's own rounded exponent is what keeps the ends of the range
        // correct (round-26 audit R26-9).
        // Read d+3 significant digits: enough to round the significand at
        // `d` decimals AND to see the leftover digit that decides the round.
        std::snprintf(buf, sizeof(buf), "%.*e", decimals + 2, val);
        const char* ep = std::strchr(buf, 'e');
        const int e10 = ep ? std::atoi(ep + 1) : 0;
        // Largest multiple of 3 <= e10, floored (C's / truncates toward 0).
        e3 = e10 >= 0 ? (e10 / 3) * 3 : -(((-e10) + 2) / 3) * 3;
    }

    // The significand carries (e10 - e3 + 1) integer digits, i.e. 1..3, and
    // is printed with exactly d DECIMALS — so the digit count kept is
    // (int_digits + d).  Both are decided on the DIGIT STRING, not on a
    // scaled double: `val / pow(10, e3)` overflows at the top of the range
    // and underflows at the denormals (the defect R26-9 removed from the E
    // formatter), and no single `%e` call rounds the way gfortran does —
    // `9.99995` with d=4 must carry to `10.0000`, which `%.5e` (6
    // significant digits) does not do while `%.4e` (5) does.
    std::string mant;
    if (absv == 0.0) {
        // Zero has no decade band of its own: gfortran prints ONE integer
        // digit and d fraction digits ("EN12.4 on 0.0 -> 0.0000E+00").
        const bool neg_zero =
#if defined(F2C_FC_GFORTRAN)
            std::signbit(val);
#else
            false;
#endif
        mant = std::string(neg_zero ? "-" : "") + "0."
               + std::string(decimals, '0');
    } else {
        // Scale into the band and let the C library round it: measured, a
        // plain `%.*f` reproduces gfortran's EN rounding exactly (12.05 ->
        // 12.1, 12.25 -> 12.2, 12.345 -> 12.3), because libc rounds in
        // decimal space where a hand-rolled digit-string round does not.
        //
        // The scale factor `pow(10, e3)` is exact for every |e3| <= 308, so
        // the one reachable hazard is the ratio overflowing/underflowing at
        // the very ends of the range where `%.*e` reports a 4-digit exponent.
        // Those go through `%.*e` directly, which has no such step and
        // matches gfortran there (measured EN15.6 on 1.5D-323 ->
        // "  14.821969-324").
        const double p10 = std::pow(10.0, (double)e3);
        const double scaled = val / p10;
        if (!std::isfinite(scaled)) {
            // Ratio overflowed (|e3| at the end of the range).  Scale in two
            // steps so neither factor leaves the double range: 10^e3 =
            // 10^(e3/2) * 10^(e3 - e3/2).
            const double half = std::pow(10.0, (double)(e3 / 2));
            const double rest = std::pow(10.0, (double)(e3 - e3 / 2));
            std::snprintf(buf, sizeof(buf), "%.*f", decimals, (val / half) / rest);
        } else {
            std::snprintf(buf, sizeof(buf), "%.*f", decimals, scaled);
        }
        mant = buf;
        const size_t dp2 = mant.find('.');
        if (dp2 == std::string::npos) { mant += "."; }
        const size_t cur = mant.size() - mant.find('.') - 1;
        if ((int)cur < decimals) mant.append(decimals - (int)cur, '0');
    }

    // Exponent spelling.  Two digits carry the 'E'; a three-digit exponent
    // is written WITHOUT the letter (same convention fortran_e_format uses),
    // which is also what a value at the end of the range shows — measured
    // EN15.6 on 1.5D-323 -> "  14.821969-324".
    char exp_buf[16];
    std::string exp_result;
    if (e3 >= 100 || e3 <= -100) {
        std::snprintf(exp_buf, sizeof(exp_buf), e3 < 0 ? "-%03d" : "+%03d",
                      e3 < 0 ? -e3 : e3);
        exp_result = exp_buf;                       // no letter
    } else {
        std::snprintf(exp_buf, sizeof(exp_buf), e3 < 0 ? "E-%02d" : "E+%02d",
                      e3 < 0 ? -e3 : e3);
        exp_result = exp_buf;
    }

    std::string result = mant + exp_result;
    if ((int)result.size() <= width)
        return std::string(width - result.size(), ' ') + result;

    // Overflow: asterisks.  Unlike E/ES there is no compact form to try —
    // the engineering significand already has the fewest integer digits its
    // decade band allows, so there is never a leading zero to drop
    // (measured: EN9.4 on 0.0 -> "*********").
    return std::string(width, '*');
}
#endif

// ── Zero sign, per target compiler ──────────────────────────────
//
// gfortran (-fsign-zero default) prints the sign bit of a negative zero;
// ifort drops it.  Measured on the real compilers, ``-0.0`` in F8.2:
//
//     gfortran "   -0.00"        ifort "    0.00"
//
// libc's ``%.*f`` follows the gfortran convention, so every place that hands
// a value straight to snprintf has to normalize the bit pattern for an ifort
// build.  (``val == 0.0`` is true for -0.0 as well, so no signbit test is
// needed — assigning 0.0 produces a positive zero.)
//
// The E/D/G-via-E and EN formatters decide the sign themselves and already
// branch on F2C_FC_GFORTRAN; this is for the F-edited paths (the standalone
// F descriptor and G's F branch), which are the ones that reach for libc.
//
// Found when the format matrix became a generated e2e and ran in the ifort
// configuration for the first time: tests/unit drove g++ directly, with no
// compiler macro defined, so only the gfortran behaviour had ever been
// exercised.
inline double target_zero_sign(double val) {
#if defined(F2C_FC_GFORTRAN)
    return val;
#else
    return (val == 0.0) ? 0.0 : val;
#endif
}

// ── Fortran G format: Gw.d → F(w-4).(d-1) + 4 trailing spaces, or Ew.d ──
// `exp_width` is the Ee of the fixed-width G w . d E e form (0 when the
// format gave none); the field is then right-justified in w - (e+2) and
// trailed by e+2 blanks, and the E arm writes exactly e exponent digits.
// `exp_digits` is the exponent digit count the unlimited form uses — the
// count the KIND's exponent range needs, which is what there is to fall back
// on when the format supplies no width at all.
std::string fortran_g_format(double val, int width, int decimals,
                             int exp_width = 0, int exp_digits = 2);
#if !defined(F2C_RT_EXTERN_DECL)
F2C_RT_INLINE std::string fortran_g_format(double val, int width, int decimals,
                                           int exp_width, int exp_digits) {
    // F2018 13.10.5.  Write |val| rounded to d significant digits as
    // 0.d1d2... x 10^e (so e = floor(log10|v|) + 1).  If 0 <= e <= d the
    // value is edited with F and d - e fraction digits; otherwise with E and
    // d fraction digits.  Both branches right-justify in w-4 and append 4
    // blanks (13.10.5.2).
    //
    // Classifying by MAGNITUDE (10^-d <= |v| < 10^d, the previous rule) is a
    // different test: it put 12.345 in the F branch with d-1 = 3 fraction
    // digits ("12.345") where gfortran prints "12.35", and it kept 0.012345 in
    // F where gfortran uses E (round-26 audit R26-2).
    // A non-finite value has no exponent of its own, so the classification
    // below would read `(int)std::floor(std::log10(nan))` — an out-of-range
    // float-to-int conversion, and in practice a branch into the F arm, where
    // snprintf prints libc's "-nan".  gfortran edits it with E, which is the
    // same right-justified character string G shows for a finite value that
    // cannot be F-edited (round-26 follow-up, R26-10).
    if (std::isnan(val) || std::isinf(val)) {
        // The unlimited field is the text's own width, so the 3/4-character
        // spelling is returned unpadded (measured: G0 on NaN -> "NaN", on
        // -inf -> "-Inf"); a fixed width right-justifies it in w.
        if (width == 0) return fortran_nonfinite_text(val, val < 0 ? 4 : 3);
        return fortran_e_format(val, width, decimals, 'E');
    }

    double absv = std::fabs(val);
    // Zero has no exponent of its own; gfortran prints it with d-1 fraction
    // digits (G12.4 on 0.0 -> "0.000"), which is the e == 1 shape below.
    int e = (absv == 0.0) ? 1 : 0;
    if (absv > 0.0) {
        e = (int)std::floor(std::log10(absv)) + 1;
        // Rounding to d significant digits can carry into a new decade
        // (9.99 with d=2 rounds to 10, whose fraction exponent is one
        // higher), so re-read it from the rounded value.
        int fd_e = decimals - e;
        double p = std::pow(10.0, fd_e < 0 ? 0 : fd_e);
        double r = std::round(absv * p) / p;
        if (r > 0.0) e = (int)std::floor(std::log10(r)) + 1;
    }
    if (e >= 0 && e <= decimals) {
        int fd = decimals - e;
        if (fd < 0) fd = 0;
        char num[1024];
        if (fd == 0) {
            // Fortran F editing with d=0 still writes the decimal point.
            snprintf(num, sizeof(num), "%.0f", target_zero_sign(val));
            size_t n = strlen(num);
            if (n + 1 < sizeof(num)) { num[n] = '.'; num[n + 1] = '\0'; }
        } else {
            snprintf(num, sizeof(num), "%.*f", fd, target_zero_sign(val));
        }
        std::string s(num);
        // G0.d — the UNLIMITED form.  w == 0 means the processor selects the
        // field width, so the field is exactly the value's own text: no
        // padding, no trailing blanks, no asterisk fill, and no compact form
        // (there is no width to overflow).  Measured on gfortran 15.2:
        // G0.2 on 0.3 -> "0.30", on 12.36 -> "12.", G0.5 on -10000. ->
        // "-10000.".
        if (width == 0) return s;
        // F(w-4) is the field the digits must fit; the last 4 columns are
        // always blanks.  The Ee form reserves e+2 columns for an exponent
        // of e digits plus its letter and sign instead of the usual 4.
        // gfortran's overflow rule (13.10.5.2 with the
        // numeric-editing overflow rule): the compact form drops the '0'
        // before the decimal point if that makes it fit (G8.4 on 0.0 ->
        // ".000"), and a value that still does not fit asterisk-fills the
        // WHOLE w columns.  Truncating instead silently dropped digits
        // (G8.4 on 0.0 printed "0.00" where gfortran prints ".000").
        const int tail = (exp_width > 0) ? exp_width + 2 : 4;
        const int fw = width - tail;
        if ((int)s.size() > fw) {
            const size_t dot = s.find('.');
            if (dot != std::string::npos && _leading_zero_droppable(s, dot)) {
                std::string c = s.substr(0, dot - 1) + s.substr(dot);
                if ((int)c.size() <= fw) s = c;
                else return std::string(width, '*');
            } else {
                return std::string(width, '*');
            }
        }
        if ((int)s.size() < fw) s.insert(0, fw - (int)s.size(), ' ');
        s.append(width - (int)s.size(), ' ');
        return s;
    }
    // E arm.  The significand is "0." followed by exactly `decimals` digits
    // (what the F arm's d significant digits mean in exponent form), so it
    // is read off libc's %.*e — which rounds in decimal exponent space, with
    // no pow() to overflow at the ends of the range.
    char ebuf[1024];
    std::snprintf(ebuf, sizeof(ebuf), "%.*e", decimals > 0 ? decimals - 1 : 0, val);
    std::string es(ebuf);
    size_t epos = es.find('e');
    if (epos == std::string::npos) return std::string(width ? width : 1, '*');
    int e10 = std::atoi(es.c_str() + epos + 1);
    std::string digits = es.substr(0, epos);
    std::string sign;
    if (!digits.empty() && (digits[0] == '-' || digits[0] == '+')) {
        if (digits[0] == '-') sign = "-";
        digits.erase(0, 1);
    }
    size_t dpos = digits.find('.');
    if (dpos != std::string::npos) digits.erase(dpos, 1);
    const int e_val = e10 + 1;
    const int mag = e_val < 0 ? -e_val : e_val;
    // The exponent part spells its sign, its digits, and then pads the digit
    // run to the field's exponent width with leading zeros.
    auto exp_part = [&](int ewidth) {
        std::string md = std::to_string(mag);
        if (static_cast<int>(md.size()) < ewidth)
            md.insert(0, ewidth - md.size(), '0');
        return std::string(e_val < 0 ? "E-" : "E+") + md;
    };
    if (width == 0) {
        // G0.d — no width to overflow, so no asterisk arm: the exponent is
        // always spellable because it is the kind's own digit count.
        return sign + "0." + digits + exp_part(exp_digits);
    }
    if (exp_width > 0) {
        // G w . d E e — the exponent carries exactly e digits (always with
        // its letter).  An exponent that does not fit in e digits makes the
        // WHOLE field asterisks; the compact form is not tried, because the
        // overflow is in the exponent, not in the significand (measured:
        // Gw.4E2 on 1.0d100 -> all '*' at every w, Gw.4E3 -> "0.1000E+101").
        int need = 1;
        for (int m = mag; m >= 10; m /= 10) need++;
        if (need > exp_width) return std::string(width, '*');
        const std::string xb = exp_part(exp_width);
        std::string mant = sign + "0." + digits;
        std::string s = mant + xb;
        if ((int)s.size() <= width) return std::string(width - s.size(), ' ') + s;
        const size_t dot = mant.find('.');
        if (dot != std::string::npos && _leading_zero_droppable(mant, dot)) {
            std::string c = mant.substr(0, dot - 1) + mant.substr(dot) + xb;
            if ((int)c.size() <= width) return std::string(width - c.size(), ' ') + c;
        }
        return std::string(width, '*');
    }
    return fortran_e_format(val, width, decimals, 'E');
}
#endif

// ── Marker-spec decoding helpers ───────────────────────────────
// fortran_format_to_printf bakes the width/decimals(/scale) of an
// E/D/G/Z descriptor directly into the control-char marker text
// ("\x01S14.6,0" etc.).  Decoding that static text with libc sscanf on
// every formatted value was measurable overhead in hot WRITE loops (the
// marker never changes), so parse the fixed digit fields with a tiny
// manual scanner instead.  Mirrors sscanf("%d.%d") / sscanf("%d.%d,%d")
// exactly: leading non-digit stops, '.' separates w from d, ',' separates
// scale, and a missing field stays at its default 0.
inline void _decode_marker_wd(const char* p, int& w, int& d) {
    w = d = 0;
    while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); ++p; }
    if (*p == '.') {
        ++p;
        while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); ++p; }
    }
}
inline void _decode_marker_wd_scale(const char* p, int& w, int& d, int& scale,
                                    int* exp_digits = nullptr) {
    w = d = scale = 0;
    if (exp_digits) *exp_digits = 0;
    while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); ++p; }
    if (*p == '.') {
        ++p;
        while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); ++p; }
    }
    if (*p == ',') {
        ++p;
        if (*p == '-') { scale = 0; ++p; while (*p >= '0' && *p <= '9') { scale = scale * 10 + (*p - '0'); ++p; } scale = -scale; }
        else while (*p >= '0' && *p <= '9') { scale = scale * 10 + (*p - '0'); ++p; }
    }
    // Optional third field: the Ee exponent digit count (0 = not given).
    if (exp_digits && *p == ',') {
        ++p;
        while (*p >= '0' && *p <= '9') { *exp_digits = *exp_digits * 10 + (*p - '0'); ++p; }
    }
}

// ── Format a value with a custom Fortran marker spec ─────────────
// fortran_format_to_printf encodes E/D/G/Z formats as control-char
// markers ("\x01E12.4,0", "\x01G12.4", "\x01Z8.2", ...) because they
// have no printf equivalent.  This helper turns one marker plus a value
// into the formatted text, and is the SINGLE source of truth for marker
// formatting: both the external-WRITE path (write_builder::write_one_fmt)
// and the internal-WRITE path (sprintf_builder::operator,) dispatch here.
// Non-numeric values written with a numeric format produce a blank field
// of width w (Fortran: writing a non-numeric to a numeric format).
// Defined near the other F-field helpers, below; the \x01F marker reuses it.
std::string _fmt_numeric_field(const char* spec, bool is_int,
                               long long ival, double dval);
// The field a G edit descriptor produces for a NON-REAL item.  A G descriptor
// is not real-only (F2018 13.10.5.3 edits a character item as A, an integer
// as I and a logical as L), and the arm below owns those cases — but it is
// instantiated for types from a later section of this header (the CHARACTER
// family and its traits), so the definition lives below the traits.
template<typename T>
inline std::string fortran_g_marker_field(int w, const T& val);
// The bit pattern a BOZ edit descriptor outputs for an item, and whether the
// item HAS one.  A REAL item is edited by its IEEE pattern and a CHARACTER
// item by its first character's code (gfortran's extension), so the answer
// needs the CHARACTER family — declared later, like the helper above.
template<typename T>
inline bool fortran_boz_value(const T& val, unsigned long long& uval);

template<typename T>
inline std::string fortran_marker_to_string(const std::string& fmt_spec, const T& val) {
    // Custom Fortran G format marker: \x01G<w>.<d>[,<e>]
    //   w == 0        the UNLIMITED forms G0 and G0.d
    //   d == 0 with   d OMITTED (G0): the processor picks the kind's
    //   w == 0        round-trip digit count.  A fixed-width field never
    //                 omits d, so `w != 0, d == 0` is an explicit `.0`
    //                 (no decimals) — see the G arm of the format parser.
    //   <e>           the exponent width of the fixed-width Gw.dEe form
    if (fmt_spec.size() >= 2 && static_cast<unsigned char>(fmt_spec[0]) == 0x01 && fmt_spec[1] == 'G') {
        int w = 0, d = 0, ew = 0;
        _decode_marker_wd(fmt_spec.c_str() + 2, w, d);
        const size_t comma = fmt_spec.find(',', 2);
        if (comma != std::string::npos) ew = std::atoi(fmt_spec.c_str() + comma + 1);
        if constexpr (std::is_floating_point_v<std::decay_t<T>>) {
            // The processor's defaults are the KIND's: the decimal digit
            // count that round-trips the value (9 / 17 / 36 for 4-, 8- and
            // 16-byte reals) and the digit count its exponent range needs
            // (2 / 3 / 4).  Measured on gfortran 15.2: G0 on 1234.5 real(4)
            // -> "1234.50000", on 0.3d0 real(8) -> "0.29999999999999999",
            // on 1.0/3.0 real(16) -> "0.3333...317"; G0 on 1.0e20 real(4)
            // -> "0.100000002E+21" against real(8) "0.1000000...E+021".
            const int kind_size = (int)sizeof(std::decay_t<T>);
            const int digits = (kind_size >= 16) ? 36 : (kind_size >= 8) ? 17 : 9;
            const int edigits = (ew > 0) ? ew
                              : (kind_size >= 16) ? 4 : (kind_size >= 8) ? 3 : 2;
            int dd = (w == 0 && d == 0) ? digits : d;
            return fortran_g_format((double)val, w, dd, ew, edigits);
        } else {
            return fortran_g_marker_field(w, val);
        }
    }
    // Custom Fortran F format marker: \x01F<w>.<d>,<scale>
    // Only a kP-scaled F field needs it (see fortran_format_to_printf); the
    // kP scale factor multiplies the value by 10^k before the field rules
    // (width, asterisk fill, F0.d unlimited width) apply, and those rules are
    // _fmt_numeric_field's, so the scaled value is fed straight back into it
    // as an ordinary '%<w>.<d>f' spec.
    if (fmt_spec.size() >= 2 && static_cast<unsigned char>(fmt_spec[0]) == 0x01 && fmt_spec[1] == 'F') {
        int w = 0, d = 0, scale = 0;
        _decode_marker_wd_scale(fmt_spec.c_str() + 2, w, d, scale);
        if constexpr (std::is_floating_point_v<std::decay_t<T>> ||
                      std::is_same_v<std::decay_t<T>, f2c_r4> ||
                      std::is_same_v<std::decay_t<T>, f2c_r8>) {
            double scaled = (double)val;
            for (int i = 0; i < (scale < 0 ? -scale : scale); i++)
                scaled *= (scale < 0 ? 0.1 : 10.0);
            std::string fspec = "%" + std::to_string(w) + "." + std::to_string(d) + "f";
            return _fmt_numeric_field(fspec.c_str(), false, 0, scaled);
        } else {
            return std::string(w, ' ');
        }
    }
    // Custom Fortran BOZ format markers: \x01Z<w>.<d> (hex), \x01O<w>.<d>
    // (octal), \x01B<w>.<d> (binary).  All three edit the item's stored bit
    // pattern; B and O were not implemented at all, so '(B64.0)' fell through
    // to the literal-text path and printed "B64.0" (gap_dg_pr117820).
    if (fmt_spec.size() >= 2 && static_cast<unsigned char>(fmt_spec[0]) == 0x01
            && (fmt_spec[1] == 'Z' || fmt_spec[1] == 'O' || fmt_spec[1] == 'B')) {
        const int base = (fmt_spec[1] == 'Z') ? 16 : (fmt_spec[1] == 'O') ? 8 : 2;
        int w = 0, d = 0;
        _decode_marker_wd(fmt_spec.c_str() + 2, w, d);
        // w == 0 is the unlimited field B0/O0/Z0 — the value's own digit
        // count (measured: B0 on 43 -> "101011", Z0 on 1_8<<63 ->
        // "8000000000000000").  It is NOT a width of 1.
        //
        // The edited VALUE is the item's stored bit pattern, and the item's
        // own type sets its width — never sign-extend to 64 bits: i4 int32 -1
        // → "FFFFFFFF" (Z8 fits), while i8 int64 -1 needs 16 hex digits and
        // overflows Z8 → asterisks.  gfortran edits a REAL the same way (its
        // IEEE pattern: B0 on 325.56 real(4) -> "100001110100010110001111010
        // 1110") and a CHARACTER by its code (Z0 on 'g' -> "67"), which is
        // what the reference's BOZ round-trip test relies on.
        unsigned long long uval = 0;
        const bool have_value = fortran_boz_value(val, uval);
        if (!have_value) return std::string(w, ' ');
        {
            // Significant digits in this base (never zero-padded here: the
            // field pads to d and then to w, exactly as gfortran does —
            // measured B8.0 on 43 -> "  101011", B4.0 -> "****").
            std::string digs;
            if (base == 16) {
                char hb[32];
                std::snprintf(hb, sizeof(hb), "%llX", uval);
                digs = hb;
            } else {
                static const char* kdig = "0123456789ABCDEF";
                unsigned long long _v = uval;
                do {
                    digs.insert(digs.begin(), kdig[_v % (unsigned)base]);
                    _v /= (unsigned)base;
                } while (_v != 0);
            }
            int n_digits = (int)digs.size();
            int min_digits = (d > n_digits) ? d : n_digits;
            // w == 0 (B0/O0/Z0) has no field to overflow and no padding.
            if (w == 0) w = min_digits;
            if (min_digits > w) return std::string(w, '*');
            if (min_digits > n_digits)
                digs.insert(0, (size_t)(min_digits - n_digits), '0');
            if ((int)digs.size() < w)
                digs.insert(0, (size_t)(w - (int)digs.size()), ' ');
            return digs;
        }
    }
    // Custom Fortran E/D/ES/EN format marker:
    //   \x01E<w>.<d>,<scale>  \x01D<w>.<d>,<scale>
    //   \x01S<w>.<d>,0        (ES — mantissa in [1,10))
    //   \x01N<w>.<d>,0        (EN — engineering notation)
    if (fmt_spec.size() >= 2 && static_cast<unsigned char>(fmt_spec[0]) == 0x01 &&
        (fmt_spec[1] == 'E' || fmt_spec[1] == 'D' || fmt_spec[1] == 'S' || fmt_spec[1] == 'N')) {
        int w = 0, d = 0, scale = 0, ew = 0;
        _decode_marker_wd_scale(fmt_spec.c_str() + 2, w, d, scale, &ew);
        // d is ALWAYS spelled in the marker (the translator resolves an
        // omitted count to 6), so a 0 here is an explicit `.0` — a legal
        // E5.0 field.  Defaulting it to 6 turned the field into "1.000000".
        if (w == 0) w = 12;
        if constexpr (std::is_floating_point_v<std::decay_t<T>> ||
                      std::is_same_v<std::decay_t<T>, f2c_r4> ||
                      std::is_same_v<std::decay_t<T>, f2c_r8>) {
            // EN is engineering notation, NOT a scaled E: its exponent is
            // the largest multiple of 3 not exceeding the value's decimal
            // exponent, so the significand has 1..3 digits before the point.
            // It was previously fed to fortran_e_format with scale 1 — i.e.
            // implemented as ES, giving "1.2345E+01" where gfortran prints
            // "12.3450E+00".
            if (fmt_spec[1] == 'N')
                return fortran_en_format((double)val, w, d);
            int eff_scale = (fmt_spec[1] == 'S') ? 1 : scale;
            char exp_char = (fmt_spec[1] == 'D') ? 'D' : 'E';
            return fortran_e_format((double)val, w, d, exp_char, eff_scale, ew);
        } else {
            return std::string(w, ' ');
        }
    }
    return std::string();
}

// Detect a top-level '$' control in a Fortran FORMAT string.
// The legacy F77 '$' extension suppresses the trailing newline ONLY when it
// appears at the top level of the format (outside quoted character literals
// and Hollerith constants).  A '$' inside a quoted literal (e.g. 'AAA $') or
// inside nH Hollerith content (e.g. 1h$) is an ordinary character and must
// NOT suppress the record terminator.  This mirrors the literal/Hollerith
// skipping rules of fortran_format_to_printf.
inline bool format_has_dollar_control(const char* fmt) {
    if (!fmt) return false;
    const char* p = fmt;
    while (*p == ' ' || *p == '\t') ++p;
    bool has_outer_paren = (*p == '(');
    int depth = 0;
    if (has_outer_paren) {
        depth = 1;
        p++;
    }
    while (*p) {
        char c = *p;
        // Quoted character literal: '...' or "..." with Fortran doubled
        // quote escapes ('' → ' and "" → ").  All content is literal.
        if (c == '\'' || c == '"') {
            char quote = c;
            p++; // skip opening quote
            while (*p) {
                if (*p == quote) {
                    if (*(p + 1) == quote) p += 2;  // doubled quote → literal
                    else { p++; break; }            // end of literal
                } else {
                    p++;
                }
            }
            continue;
        }
        // Hollerith constant: nH<chars> — the n chars are literal content.
        if (c >= '0' && c <= '9') {
            const char* num = p;
            while (*p >= '0' && *p <= '9') p++;
            if (*p == 'H' || *p == 'h') {
                int count = 0;
                for (const char* q = num; q < p; q++)
                    count = count * 10 + (*q - '0');
                p++; // skip H
                for (int i = 0; i < count && *p; i++) p++;
                continue;
            }
            p = num; // not a Hollerith — rescan the digits
        }
        // F2018 13.2.2 ¶2: characters following the closing ')' of the format
        // specification have no effect on its interpretation.
        if (has_outer_paren) {
            if (c == '(') { ++depth; p++; continue; }
            if (c == ')') {
                --depth;
                p++;
                if (depth == 0) return false;
                continue;
            }
        }
        if (*p == '$') return true;
        p++;
    }
    return false;
}

// Convert a Fortran FORMAT string to a C printf-style format.
// e.g. "(I5, F10.3)"  →  "%5d %10.3f"
//      "(4('one',i2,:))" → "one%2done%2done%2done%2d"
// ``unlimited_group_out`` (optional): set to true when the format contains an
// unlimited repeat group ``*(...)`` at top level.  F2018 13.4.4 makes that
// group repeat for as many items as the data list has WITHOUT starting a new
// record — the one place format reversion does not end the record — so the
// writer has to be told the format has one.  Stated out-of-band rather than
// as another control marker: the existing markers are group/positioning
// state every scan site already interprets, and this is a property of the
// whole format.
std::string fortran_format_to_printf(const char* fmt,
                                     bool* unlimited_group_out = nullptr,
                                     bool* invalid_out = nullptr);
#if !defined(F2C_RT_EXTERN_DECL)
F2C_RT_INLINE std::string fortran_format_to_printf(const char* fmt,
                                                   bool* unlimited_group_out,
                                                   bool* invalid_out) {
    if (unlimited_group_out) *unlimited_group_out = false;
    if (invalid_out) *invalid_out = false;
    if (!fmt || !*fmt) return "%g\n";

    // Did this format contain anything gfortran rejects as MALFORMED?
    //
    // A malformed format is an ERROR CONDITION of the I/O statement
    // (F2018 12.11.5), not literal text: gfortran reports IOSTAT 5006 and
    // transfers to ERR= WITHOUT touching the record, where this translator
    // used to emit the unrecognized characters verbatim and report nothing.
    // Measured on gfortran 15.2 (internal WRITE, runtime-built format):
    //
    //   (foo) (I) (F) (G) (D) (E) (B) (O) (Z) (ES15) (I-5) (0X,I5)
    //   (I5.9) (F8.) (I5,) (P) (DT)                       -> 5006
    //   (A) (L) (G0) (I5) (I0) (I5.3) (F0.3) (ES15.0)     -> 0
    //   (3X) with an item but no data-edit descriptor     -> 5006
    //
    // The rejection is decided HERE because this is the one place that
    // knows what a descriptor is; a second grammar would drift from this
    // one.  Everything below is static (a property of the format text), so
    // the answer is memoized with the rest of the parse.
    bool invalid = false;

    std::string result;
    const char* p = fmt;
    int current_scale = 0; // P scale factor for E/D format
    int current_depth = 0; // group nesting depth
    // SP/SS/ plus-or-minus sign control for the rest of the format.
    // Sticky per statement like current_scale, and reset by S.  Only the
    // "always +" form needs state: SS (default) is printf's normal
    // behaviour, and S restores that default.
    bool sign_plus = false;
    // DC/DP decimal-point mode for the rest of the format.  Sticky per
    // statement like sign_plus.  DP (the default) writes a period; DC writes
    // a COMMA, which is the only thing that distinguishes them -- the parser
    // consumed both as "a modifier, no output" and dropped the difference, so
    // '(DC,F8.3)' on 12.3456 gave "12.346" where gfortran gives "12,346".
    bool decimal_comma = false;

    // Fortran ignores blank characters inside a format specification
    // (e.g. "E1 2. 4" is the same as "E12.4").  Blank-embedded numeric
    // fields arise naturally when a runtime format string is assembled
    // from I2/A1 pieces (gap_varfmt_internal_write builds "(1P 3E12. 4)").
    // Skip blanks while scanning a numeric field so they never truncate
    // the field.
    auto skip_blanks = [](const char* q) {
        while (*q == ' ' || *q == '\t') ++q;
        return q;
    };

    // Skip leading '(' and trailing ')'
    if (*p == '(') p++;

    // Recursive helper: parse a format group until ')' or end
    std::function<void(int)> parse_group = [&](int outer_repeat) {
        for (int rep = 0; rep < outer_repeat; rep++) {
            while (*p && *p != ')') {
                const char* start_of_iter = p;
                char c = *p;

                // Skip whitespace (spaces between format specifiers)
                if (c == ' ' || c == '\t') { p++; continue; }
                // Skip commas
                if (c == ',') { p++; continue; }
                // Slash: newline
                if (c == '/') { result += "\n"; p++; continue; }
                // Colon: stop if no more items (runtime handles via \x05 marker)
                if (c == ':') { result += '\x05'; p++; continue; }
                // Dollar: suppress newline
                if (c == '$') { p++; continue; }

                // String literal: '...' or "..."
                // Fortran doubled quotes: '' → '  and  "" → "
                if (c == '\'' || c == '"') {
                    char quote = c;
                    p++; // skip opening quote
                    while (*p) {
                        if (*p == quote) {
                            if (*(p+1) == quote) {
                                // Fortran doubled quote → one literal quote
                                result += quote;
                                p += 2;
                            } else {
                                // Single quote → end of literal
                                p++;
                                break;
                            }
                        } else {
                            // '%' is an ordinary Fortran literal char but the
                            // printf conversion marker in the output format —
                            // escape it to "%%" (printf prints a single '%').
                            if (*p == '%') result += "%%";
                            else result += *p;
                            p++;
                        }
                    }
                    continue;
                }

                // Repeat count (digits before a format letter or '(')
                int repeat = 0;
                const char* num_start = p;
                while (*p >= '0' && *p <= '9') {
                    repeat = repeat * 10 + (*p - '0');
                    p++;
                }
                // Were those digits WRITTEN, or is repeat still 0 because the
                // descriptor had no count?  A bare X is one space, but `0X`
                // is a malformed descriptor (gfortran 5006), and a bare I is
                // malformed while I0 is the unlimited field — both hang on
                // "a count was given, and it was zero".
                const bool count_given = (p > num_start);
                // A count that was WRITTEN as zero (`0X`), as opposed to a
                // descriptor with no count at all (`X`).  repeat is about to
                // be defaulted to 1, so the fact has to be recorded here.
                const bool zero_count = count_given && repeat == 0;
                // The UNLIMITED format item `*(...)` (F2018 13.4 R1301): the
                // group is repeated as many times as the data list needs.
                // The marker is the '*' being consumed here; left in the
                // text it was emitted as a literal character, so
                // '(*(2(E15.7)))' printed a leading '*' (gap_dg_fmt_unlimited).
                bool unlimited_group = false;
                if (*p == '*') { unlimited_group = true; p++; }
                // Handle scale factor: nP, +nP, -nP (e.g. 1pe21.13, +2pe9.2)
                // IMPORTANT: Check for P BEFORE defaulting repeat to 1,
                // otherwise 0p would store scale=1 instead of scale=0.
                if (*p && toupper((unsigned char)*p) == 'P') {
                    // If no digits before P (bare "P"), default to scale=1 (ifort behavior).
                    // If digits were present, use the parsed repeat value (0 for "0p", etc.).
                    current_scale = (p == num_start) ? 1 : repeat;
                    p++; // skip P
                    // Now re-parse the next specifier
                    num_start = p;
                    repeat = 0;
                    while (*p >= '0' && *p <= '9') {
                        repeat = repeat * 10 + (*p - '0');
                        p++;
                    }
                    if (repeat == 0) repeat = 1;
                    continue; // re-start the while loop with the new position
                }
                if (repeat == 0) repeat = 1;
                if (*p == '+' || *p == '-') {
                    // Try to parse as signed P scale factor: +kP or -kP
                    const char* after = p + 1;
                    int sv = 0, sign = (*p == '-') ? -1 : 1;
                    while (*after >= '0' && *after <= '9') { sv = sv * 10 + (*after - '0'); after++; }
                    if (sv > 0 && *after && toupper((unsigned char)*after) == 'P') {
                        current_scale = sign * sv;
                        p = after + 1; // skip past P (point to next format spec start)
                        // Do NOT re-parse repeat here — let the while loop do it
                        continue; // re-start the while loop to parse the next spec
                    }
                    // else fall through to switch(default) which outputs the sign as literal
                }
                // NOTE: no descriptor resets current_scale.  The kP scale
                // factor is part of the FORMAT state — F2018 13.8.2.6 gives
                // it to F, E, D and G and the standard keeps it "in effect
                // until the next P edit descriptor", so an I, A, X, Z or L
                // between them does not clear it.  Measured on gfortran 15.2:
                //   write(s,'(4p,i5,f10.0)') 3, 0.3742   → "    3     3742."
                //   write(s,'(2p,f8.2,3x,f8.2)') 1.5,1.5  → "  150.00     150.00"
                // Resetting here made every F field after such a descriptor
                // unscaled (PR38285: `(f14.0, 4pf14.0)` printed 0.3742).
                // E/D format preserves the scale (it was set by the previous nP)
                // If digits were followed by non-format char, backtrack
                if (p > num_start && *p && !strchr("IFEEDALGXZifedalgxzHh(/", *p)) {
                    p = num_start;
                    repeat = 1;
                    // fall through to default
                }

                c = *p;
                if (!c || c == ')' || c == ',') break;

                switch (c) {
                    case '/': {
                        // n/ — n record breaks (F2018 13.8.4).  The bare '/'
                        // form is handled above; here the repeat count has
                        // already been consumed, and dropping it collapsed
                        // `2/` to one break (gap_dg_slash_1: the writer
                        // produced one blank record where the format asked
                        // for two, so the reader fell out of step).
                        p++;
                        for (int r = 0; r < repeat; r++) result += "\n";
                        break;
                    }
                    case 'B': case 'b': {
                        // BN / BZ — blank interpretation.  A MODIFIER: it
                        // consumes no data item and prints nothing.  Falling
                        // through to default: wrote the letters into the
                        // record and swallowed the next descriptor, so
                        // '(BN,I5)' printed 'BN   42' instead of '   42' and
                        // '(BZ,I5)' printed 'B*' (round-26 audit, R26-8).
                        const char* q = p + 1;
                        if (*q && (toupper((unsigned char)*q) == 'N'
                                   || toupper((unsigned char)*q) == 'Z')) {
                            p = q + 1;
                            break;
                        }
                        // Not a recognized modifier: it is the BINARY edit
                        // descriptor Bw.d (F2018 13.7.2.4), a data item.
                        // Left to default: the letters were printed into the
                        // record and the value was never consumed
                        // (gap_dg_pr117820).
                        p++;
                        {
                            int w = 0, d = 0;
                            bool w_given = false, d_digits = false;
                            p = skip_blanks(p);
                            while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); w_given = true; p++; }
                            p = skip_blanks(p);
                            if (*p == '.') { p++; p = skip_blanks(p); while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); d_digits = true; p++; } }
                            // Bw requires its width (B0 is the unlimited
                            // field), and d must fit the width — the same
                            // rules Iw states above, measured the same way.
                            if (!w_given) invalid = true;
                            if (d_digits && w != 0 && d > w) invalid = true;
                            for (int r = 0; r < repeat; r++)
                                result += "\x01" "B" + std::to_string(w) + "." + std::to_string(d);
                        }
                        break;
                    }
                    case 'O': case 'o': {
                        // Ow.d — the OCTAL edit descriptor (F2018 13.7.2.4).
                        int w = 0, d = 0;
                        bool w_given = false, d_digits = false;
                        p++; p = skip_blanks(p);
                        while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); w_given = true; p++; }
                        p = skip_blanks(p);
                        if (*p == '.') { p++; p = skip_blanks(p); while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); d_digits = true; p++; } }
                        if (!w_given) invalid = true;
                        if (d_digits && w != 0 && d > w) invalid = true;
                        for (int r = 0; r < repeat; r++)
                            result += "\x01" "O" + std::to_string(w) + "." + std::to_string(d);
                        break;
                    }
                    case 'R': case 'r': {
                        // RN / RU / RD / RZ — rounding mode.  No output, no
                        // data item; rounding itself is left as the default
                        // (RN) since the value is already rounded by the
                        // number formatter.  '(RN,F8.3)' printed its own
                        // letters (round-26 audit, R26-8).
                        const char* q = p + 1;
                        if (*q && toupper((unsigned char)*q) == 'N') {
                            p = q + 1;   // RN: round to nearest (the default)
                            break;
                        }
                        if (*q && (toupper((unsigned char)*q) == 'U'
                                   || toupper((unsigned char)*q) == 'D'
                                   || toupper((unsigned char)*q) == 'Z')) {
                            p = q + 1;   // RU/RD/RZ: mode is not modelled, but
                            break;       // the letters must not be printed
                        }
                        break;
                    }
                    case 'S': case 's': {
                        // Sign control — SP / SS / S.  These are MODIFIERS,
                        // not output descriptors: SP makes the processor
                        // print an explicit '+' for positive values for the
                        // rest of the statement, SS restores the default
                        // (sign only when negative), S restores the default
                        // too.  None of them consumes a data item.
                        //
                        // Falling through to `default:` emitted the letters
                        // verbatim, so '(SP,I5,SS,I5)' printed
                        // 'S   42SS   42' instead of '  +42   42' and shifted
                        // every following column of the record (round-25
                        // audit, F3).
                        //
                        // NOTE: 'ES'/'EN' are consumed by the 'E' case below
                        // before this one is reached, so a leading S here is
                        // always the sign-control form.
                        const char* q = p + 1;
                        if (*q && toupper((unsigned char)*q) == 'P') {
                            sign_plus = true;
                            p = q + 1;
                        } else if (*q && toupper((unsigned char)*q) == 'S') {
                            sign_plus = false;
                            p = q + 1;
                        } else {
                            sign_plus = false;  // bare S: back to default
                            p = q;
                        }
                        break;
                    }
                    case 'I': case 'i': {
                        int w = 0, d = -1;
                        bool w_given = false;
                        p++; p = skip_blanks(p);
                        while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); w_given = true; p++; }
                        p = skip_blanks(p);
                        if (*p == '.') { p++; d = 0; p = skip_blanks(p); while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); p++; } }
                        // Iw requires its width (`(I)` is malformed, `(I0)`
                        // is the unlimited field), and a digit count larger
                        // than the field cannot be laid out (`(I5.9)` is
                        // malformed; `(I0.9)` is not).  Both measured on
                        // gfortran 15.2.
                        if (!w_given) invalid = true;
                        if (d > 0 && w != 0 && d > w) invalid = true;
                        for (int r = 0; r < repeat; r++) {
                            // I0: minimum width - just enough digits with no padding.
                            // SP sign control applies to Iw.m / I0.m as well as Iw / I0.
                            std::string spec = "%";
                            if (sign_plus) spec += "+";
                            if (w > 0) spec += std::to_string(w);
                            if (d >= 0) spec += "." + std::to_string(d);
                            spec += "d";
                            result += spec;
                        }
                        break;
                    }
                    case 'F': case 'f': {
                        int w = 0, d = 0;
                        bool w_given = false, d_given = false, d_digits = false;
                        p++; p = skip_blanks(p);
                        // Each digit run that actually CONSUMED a character
                        // states that parameter.  The flags were declared and
                        // tested but never set, so every explicit width was
                        // overwritten by the default below — `(4F10.2)`
                        // emitted 12-wide fields (measured: the record was 65
                        // characters instead of 40, so the internal-file
                        // comparison failed).
                        while (*p >= '0' && *p <= '9') {
                            w = w * 10 + (*p - '0'); w_given = true; p++;
                        }
                        p = skip_blanks(p);
                        if (*p == '.') { d_given = true; p++; p = skip_blanks(p);
                            while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); d_digits = true; p++; } }
                        // Fw.d requires the period AND a digit after it —
                        // `(F8)` and `(F8.)` are both malformed.  F0 (the
                        // unlimited field) is the one spelling allowed to
                        // omit the period, and it must then be width 0.
                        if (!d_digits && !(!d_given && w_given && w == 0))
                            invalid = true;
                        // An EXPLICIT `.0` is not an omitted d: Fw.0 is legal
                        // (gfortran requires the period) and prints the
                        // rounded integer with a trailing point — `3742.`,
                        // not `3742.000000`.  Reading "d == 0" as "d not
                        // given" turned every Fw.0 field into Fw.6.  For the
                        // same reason an explicit width of 0 is the F0.d
                        // UNLIMITED field, not an omitted width.
                        if (!w_given) w = 12;
                        if (!d_given) d = 6;
                        // A kP scale factor multiplies the value by 10^k
                        // under F as well as under E/D, so the field needs
                        // the k alongside w.d — which the printf conversion
                        // has no room for.  k == 0 (the common case) keeps
                        // the plain printf conversion; a scaled field takes
                        // the same \x01 marker route as E/D and is finished
                        // by _fmt_numeric_field, so the width/overflow rules
                        // are shared rather than duplicated.
                        if (current_scale != 0) {
                            for (int r = 0; r < repeat; r++) result += "\x01" "F" + std::to_string(w) + "." + std::to_string(d) + "," + std::to_string(current_scale);
                            break;
                        }
                        // DC turns this into the comma-separated form: the
                        // 'c' conversion is _fmt_numeric_field's marker for
                        // "build it with '.' and swap the separator"
                        // (printf has no locale-free comma spelling).
                        for (int r = 0; r < repeat; r++) result += "%" + std::string(sign_plus ? "+" : "") + std::to_string(w) + "." + std::to_string(d) + (decimal_comma ? "c" : "f");
                        break;
                    }
                    case 'E': case 'e': {
                        int w = 0, d = 0, ew = 0;
                        bool d_given = false, ew_given = false, d_digits = false;
                        p++;
                        // Handle two-letter codes: ES, EN, es, en
                        char spec_type = 'E';
                        if (*p && toupper((unsigned char)*p) == 'S') { spec_type = 'S'; p++; }
                        else if (*p && toupper((unsigned char)*p) == 'N') { spec_type = 'N'; p++; }
                        p = skip_blanks(p);
                        while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                        p = skip_blanks(p);
                        if (*p == '.') { d_given = true; p++; p = skip_blanks(p); while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); d_digits = true; p++; } }
                        // Ew.dEe / ES..Ee / EN..Ee: the suffix gives the
                        // EXPONENT DIGIT COUNT (F2018 13.7.2.3.2).  It is
                        // part of the edit descriptor, not a following
                        // descriptor, so it must be consumed here — left in
                        // the text it became a second E descriptor (and the
                        // exponent was spelled with the default two digits,
                        // so 1PE5.0E1 on 1e-4 overflowed to "*****" where
                        // gfortran prints "1.E-4").
                        p = skip_blanks(p);
                        if (*p && toupper((unsigned char)*p) == 'E'
                                && p[1] >= '0' && p[1] <= '9') {
                            ew_given = true; p++;
                            while (*p >= '0' && *p <= '9') { ew = ew * 10 + (*p - '0'); p++; }
                        }
                        // An omitted digit count defaults; an EXPLICIT `.0`
                        // is legal (E5.0) and must not become d = 6, exactly
                        // as for the F descriptor above.
                        if (w == 0) w = 12;
                        if (!d_given) d = 6;
                        // Ew.d / Dw.d require the period and a digit after
                        // it: `(E15)`, `(E15.)`, `(D15)`, `(ES15)` are all
                        // malformed (measured on gfortran 15.2).
                        if (!d_digits) invalid = true;
                        // The kP decimal-point shift must leave a legal
                        // significand.  Under E/D the digit count of the
                        // significand is d for k == 0 and d + 1 for k >= 1,
                        // so `k == 0 && d == 0` has NO digit to print at all
                        // and `k >= d + 2` needs more integer digits than the
                        // field holds.  Measured over the whole kPE12.d
                        // lattice on gfortran 15.2: `(E15.0)` and `(G15.0)`
                        // are 5006, `(1PE15.0)` and `(1PG15.0)` are not;
                        // `(2PE15.0)`, `(3PE15.1)`, `(4PE15.2)` are 5006,
                        // `(2PE15.1)`, `(3PE15.2)`, `(4PE15.3)` are not.
                        // ES/EN are exempt: their significand is always
                        // "d.ddd" whatever the scale, so (ES15.0) is legal.
                        // (A NEGATIVE k is not checked here: gfortran reaches
                        // that verdict only on the value's E path, so the
                        // check stays where the significand is built.)
                        if (spec_type == 'E' && d_digits && current_scale >= 0
                                && (current_scale >= d + 2
                                    || (current_scale == 0 && d == 0)))
                            invalid = true;
                        for (int r = 0; r < repeat; r++) {
                            // ES/EN format is not affected by P scale factor: always use scale=0
                            int eff_scale = (spec_type == 'S' || spec_type == 'N') ? 0 : current_scale;
                            // An EXPLICIT `.0` is legal only with scale 1: the
                            // number of significant digits is d+k for k < 1,
                            // so d=0,k=0 has none (F2018 13.8.2.6).  gfortran
                            // files it as an error condition of the statement
                            // — IOSTAT 5006, nothing transferred
                            // (gap_dg_fmt_zero_digits).
                            if (d_given && d == 0 && eff_scale != 1) {
                                result += "\x01!";
                                continue;
                            }
                            result += "\x01" + std::string(1, spec_type) + std::to_string(w) + "." + std::to_string(d) + "," + std::to_string(eff_scale);
                            // Third field only when the format gave Ee, so
                            // every marker without one stays byte-identical.
                            if (ew_given) result += "," + std::to_string(ew > 0 ? ew : 1);
                        }
                        break;
                    }
                    case 'D': case 'd': {
                        // DC / DP — decimal-point mode.  A MODIFIER, not the D
                        // edit descriptor: like SP/SS it applies to the rest of
                        // the statement.  Without this test 'DC'/'DP' were read
                        // as the D descriptor with no width (defaulting to
                        // 23.10), so '(DP,F8.3)' emitted a D-formatted field
                        // instead of an F one (round-26 audit, R26-8).
                        if ((p[1] == 'C' || p[1] == 'c' || p[1] == 'P' || p[1] == 'p')
                                && !(p[2] >= '0' && p[2] <= '9') && p[2] != '.' && p[2] != ' ') {
                            // DC and DP differ in exactly one thing, and it is
                            // the whole point of the pair: DC selects a comma
                            // as the decimal separator, DP (the default) a
                            // period.  Consuming both and dropping the
                            // difference left '(DC,F8.3)' printing "12.346"
                            // against gfortran's "12,346" (found when the
                            // R26-8 modifier test was turned into an e2e file
                            // that pins DC -- its docstring claimed DC was
                            // "covered separately below" and no such test
                            // existed).
                            decimal_comma = (p[1] == 'C' || p[1] == 'c');
                            p += 2;   // modifier consumed; no output, no data item
                            break;
                        }
                        int w = 0, d = 0;
                        bool d_given = false, d_digits = false;
                        p++; p = skip_blanks(p);
                        while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                        p = skip_blanks(p);
                        if (*p == '.') { d_given = true; p++; p = skip_blanks(p); while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); d_digits = true; p++; } }
                        // An omitted digit count defaults; an EXPLICIT `.0`
                        // is legal and must not become d = 10 — the same rule
                        // the F and E descriptors state above.  gfortran:
                        // `(1PD20.0)` of -8.0D0 is "             -8.D+00".
                        if (w == 0) w = 23;
                        if (!d_given) d = 10;
                        // Dw.d requires the period and a digit after it, and
                        // the kP significand must be legal (see the E arm).
                        if (!d_digits) invalid = true;
                        if (d_digits && current_scale >= 0
                                && (current_scale >= d + 2
                                    || (current_scale == 0 && d == 0)))
                            invalid = true;
                        for (int r = 0; r < repeat; r++) {
                            if (d_given && d == 0 && current_scale != 1) {
                                result += "\x01!";
                                continue;
                            }
                            result += "\x01" "D" + std::to_string(w) + "." + std::to_string(d) + "," + std::to_string(current_scale);
                        }
                        break;
                    }
                    case 'A': case 'a': {
                        int w = 0;
                        p++; p = skip_blanks(p);
                        while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                        if (w == 0) {
                            for (int r = 0; r < repeat; r++) result += "%s";
                        } else {
                            for (int r = 0; r < repeat; r++) result += "%" + std::to_string(w) + "s";
                        }
                        break;
                    }
                    case 'L': case 'l': {
                        int w = 0;
                        p++; p = skip_blanks(p);
                        while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                        if (w == 0) {
#ifdef F2C_COMPILER_IFORT
                            w = 2;
#else
                            w = 1;
#endif
                        }
                        for (int r = 0; r < repeat; r++) result += "%" + std::to_string(w) + "c";
                        break;
                    }
                    case 'X': case 'x': {
                        // X = skip n positions.  Encoded as the SAME marker as
                        // TRn, not as literal spaces: libgfortran DELAYS the
                        // blanks X produces until a data-producing descriptor
                        // ("to suppress trailing spaces", transfer.c) and a
                        // following Tn recomputes them, so X and TR must be
                        // distinguishable from a literal " " in the prefix
                        // text.  Measured on gfortran 15.2 (internal WRITE):
                        //   (10("."),t1,a5,1x,a5)      -> "RADIX ZZZZZ"   (blank)
                        //   (10("."),t1,a5," ",a5)     -> "RADIX ZZZZZ"   (blank)
                        //   (19("."),t1,g0,1x,t21,g0)  -> dots stay (X dropped)
                        //   (19("."),t1,g0," ",t21,g0) -> blank at column 6
                        // `0X` is malformed — the count must be positive
                        // (measured: `(0X,I5)` is 5006 on gfortran 15.2).
                        if (zero_count) invalid = true;
                        {
                            int n = repeat > 0 ? repeat : 1;
                            result += '\x08';
                            result += 'R';
                            result += std::to_string(n);
                            // TERMINATOR: the column's digits are adjacent to
                            // whatever comes next in the format text, and a
                            // literal may begin with a digit — `(29X,'6x6')`
                            // otherwise read the column as 296 and ate the
                            // literal's first character.  See _FMT_MARK_END.
                            result += _FMT_MARK_END;
                        }
                        p++;
                        break;
                    }
                    case 'T': case 't': {
                        // Position edit descriptors: Tn (absolute to column n),
                        // TLn (left n positions), TRn (right n positions).
                        // Positioning is resolved at OUTPUT time because the
                        // current column depends on the runtime width of the
                        // values written so far.  Encode as a control marker
                        // (0x08 + op + column) kept in the literal prefix text;
                        // write_builder/sprintf_builder interpret it lazily.
                        p++;  // skip T
                        char tab_op = 'T';
                        if (*p == 'L' || *p == 'l') { tab_op = 'L'; p++; }
                        else if (*p == 'R' || *p == 'r') { tab_op = 'R'; p++; }
                        p = skip_blanks(p);
                        int tab_col = 0;
                        while (*p >= '0' && *p <= '9') { tab_col = tab_col * 10 + (*p - '0'); p++; }
                        if (tab_col <= 0) tab_col = 1;
                        for (int r = 0; r < repeat; r++) {
                            result += '\x08';
                            result += tab_op;
                            result += std::to_string(tab_col);
                            // TERMINATOR — same reason as the X arm above: a
                            // digit-leading literal after `Tn` / `TRn` / `TLn`
                            // would otherwise extend the column number.
                            result += _FMT_MARK_END;
                        }
                        break;
                    }
                    case 'H': case 'h': {
                        // Hollerith: nH followed by n literal characters
                        int hcount = repeat;  // repeat has the count from nH
                        p++; // skip H
                        for (int r = 0; r < hcount && *p; r++) {
                            // '%' is literal Hollerith content but a printf
                            // conversion marker — escape it like literals.
                            if (*p == '%') result += "%%";
                            else result += *p;
                            p++;
                        }
                        break;
                    }
                    case 'Z': case 'z': {
                        int w = 0, d = 0;
                        bool w_given = false, d_digits = false;
                        p++; p = skip_blanks(p);
                        while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); w_given = true; p++; }
                        p = skip_blanks(p);
                        if (*p == '.') { p++; p = skip_blanks(p); while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); d_digits = true; p++; } }
                        if (!w_given) invalid = true;
                        if (d_digits && w != 0 && d > w) invalid = true;
                        for (int r = 0; r < repeat; r++) {
                            result += "\x01Z" + std::to_string(w) + "." + std::to_string(d);
                        }
                        break;
                    }
                    case 'G': case 'g': {
                        // G w . d [ E e ]  and the UNLIMITED forms G0 and G0.d.
                        //   w == 0  the processor selects the field width
                        //           (G0 / G0.d); nothing is padded and nothing
                        //           is asterisk-filled.
                        //   d == 0  two different things, told apart by w:
                        //           w == 0 is the unlimited form with d
                        //           OMITTED (G0), where the consumer supplies
                        //           the kind's digit count; w != 0 is an
                        //           explicit `.0`, which prints no decimals
                        //           (`1PG15.0` of 1e5 is "1.E+05").  F2018
                        //           makes G0.0 illegal, so the two never
                        //           collide.
                        //   E e     the exponent width of Gw.dEe.  Only the
                        //           fixed-width form has one (gfortran: "E
                        //           specifier not allowed with g0 descriptor").
                        int w = 0, d = 0, ew = 0;
                        bool d_given = false, d_digits = false;
                        p++; p = skip_blanks(p);
                        while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                        p = skip_blanks(p);
                        if (*p == '.') { d_given = true; p++; p = skip_blanks(p); while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); d_digits = true; p++; } }
                        const char* after_d = p;
                        p = skip_blanks(p);
                        if (w != 0 && toupper((unsigned char)*p) == 'E') {
                            const char* q = skip_blanks(p + 1);
                            while (*q >= '0' && *q <= '9') { ew = ew * 10 + (*q - '0'); q++; }
                            if (ew > 0) p = q;
                        }
                        if (ew == 0) p = after_d;
                        // A fixed-width G with d OMITTED keeps the historical
                        // default; an explicit `.0` is carried as 0.
                        if (w != 0 && !d_given) d = 6;
                        // Gw.d requires the period and a digit after it; only
                        // G0 (the unlimited form) may omit them.  The kP
                        // significand rule is the E arm's, and it is what
                        // makes `(G15.0)` a format error while `(1PG15.0)` is
                        // not (measured, gfortran 15.2 — over every value).
                        if (!d_digits && !(w == 0 && !d_given)) invalid = true;
                        if (d_digits && current_scale >= 0
                                && (current_scale >= d + 2
                                    || (current_scale == 0 && d == 0)))
                            invalid = true;
                        // An explicit `.0` under a scale factor other than 1
                        // is the value-dependent form the runtime answers with
                        // 5006 (the marker "\x01!"); d must be read BEFORE
                        // the default above rewrites it.
                        const bool g_bad = d_given && d == 0 && current_scale != 1;
                        std::string gmark = "\x01" "G" + std::to_string(w) + "." + std::to_string(d);
                        if (ew > 0) gmark += "," + std::to_string(ew);
                        for (int r = 0; r < repeat; r++)
                            result += g_bad ? std::string("\x01!") : gmark;
                        break;
                    }
                    case '(': {
                        p++; // skip '('
                        const char* group_start = p; // save position for repeats
                        // Determine group depth: depth 1 = top-level (direct child
                        // of format spec), depth >= 2 = nested inside another group.
                        int group_depth = ++current_depth;
                        if (unlimited_group && group_depth == 1
                                && unlimited_group_out)
                            *unlimited_group_out = true;
                        if ((repeat > 1 || unlimited_group) && group_depth == 1) {
                            // \x02: top-level group with repeat > 1, or the
                            // UNLIMITED group *(...) — the runtime's wrap
                            // keeps reverting to it until the data runs out.
                            // Always the reversion point.
                            result += '\x02';
                        } else if (repeat > 1) {
                            // Nested group with repeat > 1: no marker needed since
                            // it's not a reversion point. Its content is processed
                            // inline within the outer group.
                        } else if (group_depth == 1) {
                            // \x03: top-level group with repeat == 1.
                            // Reversion point only if no top-level repeat>1 group.
                            result += '\x03';
                        } else {
                            // \x06: nested group with repeat == 1.
                            result += '\x06';
                        }
                        for (int r = 0; r < repeat; r++) {
                            p = group_start; // reset to group start for each repeat
                            parse_group(1);  // process one iteration
                            if (r < repeat - 1) {
                                // \x04 marks iteration boundaries within a group.
                                // The literal text between iterations (e.g., format
                                // constants like '_' between i2,i3 iterations) must be
                                // re-emitted when the group restarts on a wrapped record.
                                result += '\x04';
                            }
                        }
                        current_depth--;
                        break;
                    }
                    default: {
                        // Unknown char: output verbatim, but '%' must be
                        // escaped for the printf format (it is not a Fortran
                        // format descriptor — always literal text).
                        // An UNRECOGNIZED character is a malformed format,
                        // not literal text (gfortran: `(foo)` is 5006 and the
                        // record is left untouched).  '%' is the one exception
                        // — it is literal text that printf needs escaped.
                        if (c == '%') result += "%%";
                        else { result += c; invalid = true; }
                        p++;
                        break;
                    }
                }

                // ── INVARIANT: every iteration must consume at least one
                // character ──────────────────────────────────────────────
                // The loop condition is `*p && *p != ')'`, so an iteration
                // that leaves p where it was re-reads the SAME character
                // forever — a hang, not a wrong result.  That is reachable:
                // a descriptor case that recognizes only some spellings can
                // fall out of its `break` without advancing (the B/R cases
                // did exactly this, and their comment claimed they fell
                // through to `default:` — which a `break` does not do).
                //
                // Guarding here rather than in each case makes the property
                // hold for EVERY case, including ones added later: an
                // unhandled spelling degrades to "print the character",
                // which is what `default:` does and what Fortran's own
                // revision of an unrecognized descriptor amounts to — never
                // to "spin at 100% CPU".  A malformed format must stay
                // diagnosable (wrong output) instead of becoming an
                // undiagnosable hang.
                //
                // Reachable with a MANGLED format, not just a hand-written
                // one: the parser can hand down `( '' Matrix types:'' )`
                // whose bare `r` in "ratios" hits `case 'R'` (that spelling
                // bug is fixed separately; this guard is what keeps its
                // symptom observable rather than fatal).
                if (p == start_of_iter) {
                    if (c == '%') result += "%%";
                    else { result += c; invalid = true; }
                    p++;
                }
            }
            if (*p == ')') p++; // skip closing ')'
        }
    };

    parse_group(1);

    // Add newline
    if (result.find('\n') == std::string::npos) {
        result += "\n";
    }
    if (invalid_out) *invalid_out = invalid;
    return result;
}
#endif

inline std::string first_printf_spec(const char* fmt) {
    std::string pf = fortran_format_to_printf(fmt);
    while (!pf.empty() && (pf.back() == '\n' || pf.back() == '\r')) pf.pop_back();
    size_t pct = pf.find('%');
    if (pct == std::string::npos) return "%g";
    size_t end = pct + 1;
    while (end < pf.size() && !std::isalpha((unsigned char)pf[end])) end++;
    if (end < pf.size()) end++;
    return pf.substr(pct, end - pct);
}

// ── Write helpers ───────────────────────────────────────────────

// ── FILE*-level (internal, suffixed _fp) ────────────────────────

// ── Traits for type detection ─────────────────────────────────
template<typename U> struct is_common_arr : std::false_type {};
// The array types
template<typename U, int N> struct is_common_arr<f2c::arr<U, N>> : std::true_type {};

// ``is_common_ref`` is defined in common.h, beside the ``common_ref`` wrapper
// it describes, and is the SINGLE definition: this header used to carry its
// own copy, which is a redefinition whenever both are visible in one
// translation unit (common.h includes this one).

// ── Trait: detect fstring<N> types ──────────────────────────
template<typename T> struct is_fstring : std::false_type {};
template<size_t N> struct is_fstring<fstring<N>> : std::true_type {};
template<> struct is_fstring<fstring_view> : std::true_type {};
// A substring section (s(1:4), the Fortran s(lo:hi)) is a CHARACTER value
// with the same read surface — data()/capacity()/size() — and Fortran
// writes it exactly like one (``write(*,'(2a)') s(1:4), 'Q'``).  Without
// this the write path fell through to its ``%s`` default, which hands the
// proxy OBJECT to printf: it reads the proxy's own bytes as a C string and
// faults.  The proxy is declared in fortran_string.h, above this header.
template<typename S> struct is_fstring<substr_proxy<S>> : std::true_type {};
// A CHARACTER array whose element length is a runtime value binds as
// ``fstrs_view``.  It reaches the I/O paths the same way ``substr_proxy``
// does — as a composed operand whose TEXT lives behind ``data()`` — and
// without this it would fall through to the ``%s`` default, which hands the
// view OBJECT to printf and reads its own bytes as a C string (the same
// SIGSEGV the proxy entry above records).  ``data()``/``capacity()`` are the
// surface the is_fstring branch reads, and this type has both.
template<> struct is_fstring<fstrs_view> : std::true_type {};

// fstring_dyn (deferred-length allocatable CHARACTER) has the same
// read-only surface (data()/capacity()/len()) as fstring<N>, so it shares
// the output paths.  It is deliberately NOT folded into is_fstring: the
// I/O READ paths (io.h) write through data() with a fixed capacity, which
// is safe for fstring<N>'s raw buffer but would overflow a fstring_dyn's
// owning std::string storage.
template<typename T> struct is_fstring_dyn : std::false_type {};
template<> struct is_fstring_dyn<fstring_dyn> : std::true_type {};
// fortran_char (native-Fortran deferred-length ALLOCATABLE CHARACTER
// descriptor mirror, fortran_string.h) exposes the same read-only surface
// (data()/capacity()/len()) and shares the fstring_dyn output paths.
template<> struct is_fstring_dyn<fortran_char> : std::true_type {};
// char_component_ref (a derived type's deferred-length CHARACTER component,
// fortran_string.h) IS a fortran_char with split record storage, so it has
// the same read-only surface and shares the same output paths.
template<> struct is_fstring_dyn<char_component_ref> : std::true_type {};

// Whether an operand STATES AN ARRAY SHAPE.  One member answers it —
// ``extent(d)`` — and no scalar shape in this runtime has one, so this is
// the same question ``common.h``'s ``is_array_value`` asks (which is
// declared after this header's include site and so is not visible here).
template<typename A, typename = void>
struct ws_has_shape : std::false_type {};
template<typename A>
struct ws_has_shape<A, std::void_t<decltype(
    std::declval<const A&>().extent(0))>> : std::true_type {};

// Whether an array operand states its ELEMENT COUNT under the name
// ``count()``.  ``size()`` is the count for most representations, but not
// for every one: ``fstrs_view``'s ``size()`` is its ELEMENT LENGTH (the
// hidden ABI argument — see the class comment in fortran_string.h), so a
// walk that spells ``size()`` writes ``elem_len`` fields instead of one per
// element.  ``count()`` is the spelling that means elements wherever it
// exists.
template<typename A, typename = void>
struct ws_has_count : std::false_type {};
template<typename A>
struct ws_has_count<A, std::void_t<decltype(
    std::declval<const A&>().count())>> : std::true_type {};

// The ELEMENT COUNT of an array operand: ``count()`` where the shape states
// one, ``size()`` otherwise.  THE rule, so the formatted, list-directed and
// internal-file array walks cannot disagree about how many elements an
// operand has.
template<typename A>
inline std::size_t ws_elem_count(const A& a) {
    if constexpr (ws_has_count<A>::value) {
        return static_cast<std::size_t>(a.count());
    } else {
        return static_cast<std::size_t>(a.size());
    }
}

// An ARRAY operand the write walks element by element.
//
// ``size()`` + ``flat_elem(0)`` is the container interface, but on its own
// it is NOT the answer: the scalar CHARACTER shapes (``fstring_dyn``,
// ``fstring_view``, ``fortran_char``) also spell ``flat_elem(i)`` — there it
// means the i-th CHARACTER of ONE string — so iterating on the interface
// alone would write a string a character per field.  That is why the
// CHARACTER types are excluded.
//
// The exclusion is conditional on having no SHAPE, because one CHARACTER
// shape is an ARRAY: ``fstrs_view`` (an assumed-length / assumed-size
// CHARACTER array dummy) is registered as a CHARACTER for its
// ``data()``/``capacity()`` read surface while being a real array whose
// ``capacity()`` is its ELEMENT length.  Excluding it unconditionally made
// ``write(*,*) str`` write the FIRST ELEMENT only — measured on
// gap_dg_nested_array_constructor_3, whose reference prints ``" acac"`` and
// whose converted form printed ``" ac"``.
template<typename T, typename = void>
struct has_size_and_bracket : std::false_type {};
template<typename T>
struct has_size_and_bracket<T, std::void_t<
    decltype(std::declval<const T&>().size()),
    decltype(std::declval<const T&>().flat_elem(0))
>> : std::bool_constant<
    !std::is_same_v<std::decay_t<T>, std::string> &&
    ((!is_fstring<std::decay_t<T>>::value &&
      !is_fstring_dyn<std::decay_t<T>>::value)
     || ws_has_shape<std::decay_t<T>>::value)
  > {};

//: The element *i* of an array-shaped I/O operand, at the width the
//: CONTAINER states when the element TYPE does not.
//:
//: A CHARACTER array whose LEN is a runtime value carries ``fstring<0>`` as
//: its element type, so ``flat_elem(i)`` answers ``len() == 0`` while pointing
//: at the right bytes.  A consumer that FORMATS the view — an edit descriptor
//: reads the length — then emits a zero-width field, and the statement
//: produces nothing: measured on gap_dg_deferred_character_19's
//: ``write(buffer,'(3A5)') ca(1:3)``, whose buffer came out twenty blanks
//: while the same three elements written one by one were correct.
//:
//: The width such a container states is ``elem_len_bytes()`` — the
//: descriptor's own recorded span, the same accessor ``f2c_ptr_array.h``
//: reads for the identical reason.  It is asked only when the element type
//: carries no width of its own, so every fixed-width container returns its
//: element unchanged and this cannot change a shape it was not measured on.
template<typename A, typename = void>
struct _io_has_elem_len : std::false_type {};
template<typename A>
struct _io_has_elem_len<A, std::void_t<
    decltype(std::declval<const A&>().elem_len_bytes())>> : std::true_type {};

template<typename A>
inline decltype(auto) _io_list_elem(const A& arr, int i) {
    using E = std::decay_t<decltype(arr.flat_elem(i))>;
    if constexpr (_io_has_elem_len<A>::value && is_fstring<E>::value
                  && _ptr_runtime_char<E>::value) {
        return fstring_view(arr.flat_elem(i).data(),
                            static_cast<std::size_t>(arr.elem_len_bytes()));
    } else {
        return arr.flat_elem(i);
    }
}

// ── The G descriptor's field for a NON-REAL item ────────────────
// A G edit descriptor is not real-only: F2018 13.10.5.3 edits a CHARACTER
// item as an A field, an INTEGER item as an I field and a LOGICAL item as an
// L field.  w == 0 is the unlimited form G0 — the field is the value's own
// text — while a fixed Gw.d right-justifies it in w and takes the leftmost w
// characters when the value is longer (13.10.5.2 + Aw).  Measured on
// gfortran 15.2: G0 on 'RADIX' -> "RADIX", on 42 -> "42", on .false. ->
// "F"; G12.6 on 'ab' -> "          ab", on 42 -> "          42".
//
// Defined here rather than beside its caller because the CHARACTER family it
// dispatches over is declared just above (the trait forward declaration is
// up with the caller).
template<typename T>
inline std::string fortran_g_marker_field(int w, const T& val) {
    std::string s;
    if constexpr (std::is_same_v<std::decay_t<T>, char>) {
        s.assign(1, val);
    } else if constexpr (std::is_same_v<std::decay_t<T>, const char*> ||
                         std::is_same_v<std::decay_t<T>, char*>) {
        const char* _cstr = val;
        if (_cstr) s = _cstr;
    } else if constexpr (std::is_same_v<std::decay_t<T>, std::string>) {
        s = val;
    } else if constexpr (is_fstring<std::decay_t<T>>::value ||
                         is_fstring_dyn<std::decay_t<T>>::value) {
        // The CHARACTER family: the declared length is the field, exactly as
        // the A-format arms treat it (trailing blanks included).
        s.assign(val.data(), val.capacity());
    } else if constexpr (std::is_same_v<std::decay_t<T>, bool> ||
                         std::is_same_v<std::decay_t<T>, f2c_l4> ||
                         std::is_same_v<std::decay_t<T>, f2c_l8>) {
        s.assign(1, static_cast<bool>(val) ? 'T' : 'F');
    } else if constexpr (std::is_integral_v<std::decay_t<T>>) {
        s = std::to_string(static_cast<long long>(val));
    }
    if (w == 0) return s;
    if ((int)s.size() < w) return std::string(w - s.size(), ' ') + s;
    return s.substr(0, static_cast<size_t>(w));
}

// The stored bit pattern a BOZ edit descriptor edits (F2018 13.7.2.4), and
// whether this item type has one at all.
//
// gfortran's extension edits a REAL by its IEEE pattern and a CHARACTER by
// the code of its first character — the reference's own BOZ round-trip test
// depends on both (measured on gfortran 15.2: B0 on 325.56 real(4) ->
// "1000011101000101100011110101110", Z0 on 'g' -> "67", and reading those
// back reproduces the value).  An INTEGER keeps its two's-complement pattern
// in its OWN width, never sign-extended to 64 bits.
//
// Defined here beside fortran_g_marker_field for the same reason: the
// CHARACTER family it dispatches over is declared just above.
template<typename T>
inline bool fortran_boz_value(const T& val, unsigned long long& uval) {
    uval = 0;
    if constexpr (std::is_same_v<std::decay_t<T>, char>) {
        uval = (unsigned long long)(unsigned char)val;
    } else if constexpr (is_fstring<std::decay_t<T>>::value ||
                         is_fstring_dyn<std::decay_t<T>>::value) {
        uval = (unsigned long long)(unsigned char)
               (val.capacity() > 0 ? val.data()[0] : ' ');
    } else if constexpr (std::is_floating_point_v<std::decay_t<T>> ||
                         std::is_same_v<std::decay_t<T>, f2c_r4> ||
                         std::is_same_v<std::decay_t<T>, f2c_r8>) {
        // Assembled byte by byte with the low-order byte first, so the
        // answer does not depend on the host's endianness.
        std::decay_t<T> v = val;
        const unsigned char* src = reinterpret_cast<const unsigned char*>(&v);
        for (size_t _b = 0; _b < sizeof(std::decay_t<T>) && _b < 8; ++_b)
            uval |= (unsigned long long)src[_b] << (8 * _b);
    } else if constexpr (std::is_integral_v<std::decay_t<T>>) {
        if constexpr (sizeof(std::decay_t<T>) >= 8)      uval = (unsigned long long)(uint64_t)val;
        else if constexpr (sizeof(std::decay_t<T>) >= 4) uval = (unsigned long long)(uint32_t)val;
        else if constexpr (sizeof(std::decay_t<T>) >= 2) uval = (unsigned long long)(uint16_t)val;
        else                                             uval = (unsigned long long)(uint8_t)val;
    } else {
        return false;
    }
    return true;
}

// ═══════════════════════════════════════════════════════════════
// List-directed logical item tagging — f2c::as_logical
//
// LOGICAL*1, LOGICAL*2 and LOGICAL*16 are C++ aliases of INTEGER*1,
// INTEGER*2 and INTEGER*16 (int8_t / int16_t / __int128), so the runtime
// cannot recover logical-ness from the value type alone: list-directed
// output printed " 1"/" 0" for them where Fortran prints " T"/" F".
// (LOGICAL*4 → f2c_l4 and LOGICAL*8 → f2c_l8 have distinct runtime
// types, so they were already correct.)  A runtime-only fix is impossible
// — tagging INTEGER*1/*2/*16 as logical would break their own " 1"/" 0" —
// so the emitter wraps each LOGICAL*1/*2/*16 item of a list-directed WRITE
// in f2c::as_logical().
//
// The helper converts the tagged operand into shapes the EXISTING write
// path already formats correctly, so no write_builder overload has to
// learn about logical kinds:
//   * scalar / scalar-like wrapper → bool      (write_default_fp's bool
//       branch: " T"/" F", 2-char field, est=2 and col_pos += 2)
//   * array-shaped operand         → std::vector<f2c_l4> (the
//       existing vector overload emits one field per element)
// Fortran defines a logical as true iff its storage is non-zero, hence the
// static_cast<bool> per element.  Conversion is per ITEM, so unformatted
// and formatted WRITEs (which pass logical kinds through their own
// branches) are untouched — the emitter only tags list-directed output.
// ═══════════════════════════════════════════════════════════════

namespace detail {
// Canonical logical element: f2c_l4's Fortran .TRUE. representation
// (-1) / .FALSE. (0).  Only truthiness is carried across — the source kind
// is irrelevant to list-directed output, which prints T/F for every kind.
inline f2c_l4 logical_elem(bool b) { return f2c_l4(b ? F2C_LOGICAL_TRUE_4 : 0); }

template<typename Container>
inline std::vector<f2c_l4> logical_vec(const Container& c, int n) {
    std::vector<f2c_l4> r;
    if (n > 0) r.reserve(static_cast<size_t>(n));
    for (int i = 0; i < n; ++i) r.push_back(logical_elem(static_cast<bool>(c.flat_elem(i))));
    return r;
}
}  // namespace detail

// Array-shaped operand (f2c::arr, common_arr, std::vector, ptr_array,
// slice_proxy, C array): one tagged value per element in storage order.
template<typename T>
inline std::enable_if_t<has_size_and_bracket<T>::value || std::is_array_v<T>,
                        std::vector<f2c_l4>>
as_logical(const T& c) {
    if constexpr (std::is_array_v<T>) {
        return detail::logical_vec(c, static_cast<int>(std::extent_v<T>));
    } else {
        return detail::logical_vec(c, static_cast<int>(c.size()));
    }
}

// Scalar operand: a logical-kind variable, array element, expression result
// (bool / f2c_l4 / f2c_l8 / int8_t / int16_t / __int128) or a scalar
// wrapper (common_ref<T>, data_var<T>) exposing a bool conversion.
template<typename T>
inline std::enable_if_t<!has_size_and_bracket<T>::value && !std::is_array_v<T>,
                        bool>
as_logical(const T& v) { return static_cast<bool>(v); }

// Module deferred-shape array (fortran_array view): element access is the
// so the shape trait cannot classify it.
template<typename T, int N>
inline std::vector<f2c_l4> as_logical(const f2c::fortran_array<T, N>& a) {
    std::vector<f2c_l4> r;
    const ptrdiff_t n = a.size();
    if (n > 0) r.reserve(static_cast<size_t>(n));
    for (ptrdiff_t i = 1; i <= n; ++i)
        r.push_back(detail::logical_elem(static_cast<bool>(a(i))));
    return r;
}

// F90 scalar POINTER: auto-dereference, exactly like the write operator.
template<typename T>
inline bool as_logical(const f2c::scalar_ptr<T>& p) {
    return static_cast<bool>(*static_cast<const T*>(p.data()));
}

// Implied-DO: for_each already flattens nested implied-DO / tuple terms
// into leaf values, so collect them in write order.
template<typename F, typename R>
inline std::vector<f2c_l4> as_logical(const f2c::implied_do<F, R>& ido) {
    std::vector<f2c_l4> r;
    ido.for_each([&r](const auto& v) {
        r.push_back(detail::logical_elem(static_cast<bool>(v)));
    });
    return r;
}

template<typename T>
inline std::vector<f2c_l4> as_logical(const f2c::implied_do_ref<T>& ido) {
    std::vector<f2c_l4> r;
    ido.for_each([&r](const T& v) {
        r.push_back(detail::logical_elem(static_cast<bool>(v)));
    });
    return r;
}

// ── Trait: detect types exposing data() and size() ────────────
// The fallback output path of write_default_fp.  Distinct from
// has_size_and_bracket: fstring_dyn / fortran_char reach the fallback
template<typename T, typename = void>
struct has_data_and_size : std::false_type {};
template<typename T>
struct has_data_and_size<T, std::void_t<
    decltype(std::declval<const T&>().data()),
    decltype(std::declval<const T&>().size())
>> : std::true_type {};

// SIGN= (F2018 12.5.6.8) of the connection this statement writes to:
// 'PLUS' makes a NON-NEGATIVE numeric field carry an explicit '+'.  The
// field WIDTH is unchanged — the '+' takes one of the field's blank
// positions — so a list-directed integer is printf's "%+<w>d" over the same
// w.  Measured on gfortran 15.2: OPEN(SIGN='PLUS') then `write(10,*) 789`
// gives the 12-column record "        +789" where the default gives
// "         789".
inline bool unit_sign_plus(int unit_num) {
    if (unit_num <= 0) return false;
    std::string s;
    try { s = units().get_info(unit_num).sign; } catch (...) { return false; }
    for (auto& c : s) c = (char)toupper((unsigned char)c);
    return s == "PLUS";
}

template<typename T>
inline void write_default_fp(FILE* fp, T val, bool sign_plus = false) {
    if constexpr (std::is_same_v<T, f2c_i8>) {
        fprintf(fp, sign_plus ? " %+20lld" : F2C_FMT_I8, (long long)val);
    } else if constexpr (std::is_same_v<T, f2c_i4>) {
        fprintf(fp, sign_plus ? " %+11d" : F2C_FMT_I4, (int)val);
    } else if constexpr (std::is_same_v<T, f2c_r4>) {
#ifdef F2C_COMPILER_IFORT
        // ifort REAL*4 (float): use 7-digit ifort-compatible format
        std::string s = fortran_list_real_r4((double)val);
        fprintf(fp, "%s", s.c_str());
#else
        // gfortran REAL*4 (float): use 9-digit gfortran-compatible format
        std::string s = fortran_list_real<9>((double)val);
        fprintf(fp, "%s", s.c_str());
#endif
    }
    else if constexpr (std::is_same_v<T, f2c_r8>) {
        // DOUBLE PRECISION is 8 bytes in every configuration (f2c_r8 =
        // double; gfortran -r8 pairs -fdefault-double-8), so the double
        // formatter below always applies — the historical gfortran -r8
        // long-double branch was removed with the f2c_r8 alias.
        double dval = (double)val;
        // A positive infinity used to take a `%.21Le` branch written for a
        // long double that had overflowed to double range.  f2c_r8 is an
        // alias for double (common.h), so that branch was dead code whose only
        // remaining effect was to print a positive infinity as libc's
        // lowercase "inf" while the negative one printed "-Infinity" — and it
        // also emitted a spurious leading blank.  A positive infinity is not a
        // long double in disguise and is not special here (round-26 follow-up,
        // R26-13).
        std::string s = fortran_list_real<F2C_SIGD_R8>(dval);
        fprintf(fp, "%s", s.c_str());
    }
    else if constexpr (std::is_same_v<T, f2c_r4>) {
        // REAL*4 (float): match target compiler's list-directed format
#if defined(F2C_FC_GFORTRAN)
        std::string s = fortran_list_real<F2C_SIGD_R4>((double)val);
#else
        std::string s = fortran_list_real_r4((double)val);
#endif
        fprintf(fp, "%s", s.c_str());
    }
    else if constexpr (std::is_same_v<T, f2c_l4>) {
        fprintf(fp, " %c", val.val ? 'T' : 'F');    // Fortran: T/F
    } else if constexpr (std::is_same_v<T, f2c_l8>) {
        fprintf(fp, " %c", val.val ? 'T' : 'F');    // Fortran: T/F
    } else if constexpr (std::is_same_v<T, const char*> || std::is_same_v<T, char*>) {
        fprintf(fp, " %s", val);
    } else if constexpr (std::is_same_v<T, char>) {
        fprintf(fp, " %c", val);
    } else if constexpr (std::is_same_v<T, f2c_c8>) {
        // Fortran format: leading space, then (re,im) with no inner spaces
        // Format each component using fortran_list_real (f2c_c8 always has float components)
#ifdef F2C_COMPILER_IFORT
        std::string rs = fortran_list_real_r4((double)val.r);
        std::string is = fortran_list_real_r4((double)val.i);
        // Strip leading spaces
        size_t rs_start = rs.find_first_not_of(' ');
        size_t is_start = is.find_first_not_of(' ');
        if (rs_start != std::string::npos) rs = rs.substr(rs_start);
        if (is_start != std::string::npos) is = is.substr(is_start);
        // Strip trailing spaces
        while (!rs.empty() && rs.back() == ' ') rs.pop_back();
        while (!is.empty() && is.back() == ' ') is.pop_back();
        fprintf(fp, " (%s,%s)", rs.c_str(), is.c_str());
#else
        constexpr int cp = F2C_SIGD_R4;
        std::string rs = (std::isnan((double)val.r) || std::isinf((double)val.r))
                         ? std::string(_list_complex_nonfinite((double)val.r))
                         : fortran_list_real<cp>((double)val.r);
        std::string is = (std::isnan((double)val.i) || std::isinf((double)val.i))
                         ? std::string(_list_complex_nonfinite((double)val.i))
                         : fortran_list_real<cp>((double)val.i);
        fprintf(fp, "%s", fortran_list_complex_field(rs, is, 16).c_str());
#endif
    } else if constexpr (std::is_same_v<T, f2c_c16>) {
#ifdef F2C_COMPILER_IFORT
        {
            std::string rs = fortran_list_real<F2C_SIGD_R8>((double)val.r);
            std::string is = fortran_list_real<F2C_SIGD_R8>((double)val.i);
            size_t rs_start = rs.find_first_not_of(' ');
            size_t is_start = is.find_first_not_of(' ');
            if (rs_start != std::string::npos) rs = rs.substr(rs_start);
            if (is_start != std::string::npos) is = is.substr(is_start);
            while (!rs.empty() && rs.back() == ' ') rs.pop_back();
            while (!is.empty() && is.back() == ' ') is.pop_back();
            fprintf(fp, " (%s,%s)", rs.c_str(), is.c_str());
        }
#else
        {
            std::string rs = (std::isnan((double)val.r) || std::isinf((double)val.r))
                             ? std::string(_list_complex_nonfinite((double)val.r))
                             : fortran_list_real<F2C_SIGD_R8>((double)val.r);
            std::string is = (std::isnan((double)val.i) || std::isinf((double)val.i))
                             ? std::string(_list_complex_nonfinite((double)val.i))
                             : fortran_list_real<F2C_SIGD_R8>((double)val.i);
            fprintf(fp, "%s", fortran_list_complex_field(rs, is, 25).c_str());
        }
#endif
    } else if constexpr (std::is_same_v<T, f2c_c32>) {
        {
            std::string rs = fortran_list_real_ld(val.r);
            std::string is = fortran_list_real_ld(val.i);
            size_t rs_start = rs.find_first_not_of(' ');
            size_t is_start = is.find_first_not_of(' ');
            if (rs_start != std::string::npos) rs = rs.substr(rs_start);
            if (is_start != std::string::npos) is = is.substr(is_start);
            while (!rs.empty() && rs.back() == ' ') rs.pop_back();
            while (!is.empty() && is.back() == ' ') is.pop_back();
            fprintf(fp, " (%s,%s)", rs.c_str(), is.c_str());
        }
    } else if constexpr (std::is_same_v<T, f2c_i1>) {
        // BYTE / INTEGER*1: 5-char field (gfortran/ifort I4 + leading
        // separator space).  Must precede is_integral_v below: without a
        // dedicated branch, int8_t would print through F2C_FMT_I8 and the
        // "%20lld" specifier would mismatch the (int) argument — UB, with
        // garbage from the high register bits (e.g. -1 as 4294967295).
        fprintf(fp, sign_plus ? " %+4d" : " %4d", (int)val);
    } else if constexpr (std::is_same_v<T, f2c_i2>) {
        // INTEGER*2: 6-char field (gfortran I6)
        fprintf(fp, sign_plus ? " %+6d" : " %6d", (int)val);
    } else if constexpr (std::is_same_v<T, bool>) {
        fprintf(fp, " %c", val ? 'T' : 'F');
    } else if constexpr (std::is_same_v<T, f2c_i4>) {
        // INTEGER*4: 12-char field (separator + I11 — F2C_FMT_I4)
        fprintf(fp, sign_plus ? " %+11d" : F2C_FMT_I4, (int)val);
    } else if constexpr (std::is_same_v<T, f2c_i8>) {
        // INTEGER*8: 20-char field (%20ld, matching gfortran list-directed)
        fprintf(fp, sign_plus ? " %+20ld" : " %20ld", (long)(int64_t)val);
    } else if constexpr (std::is_integral_v<T>) {
        // Bare integral values (e.g. size_t from SIZEOF): match the target
        // compiler's list-directed field width for 8-byte integers.  ifort
        // prints a 21-digit field (" %21lld") even in i4 mode — its SIZEOF
        // returns KIND=8 there; gfortran uses 20 digits (" %20ld").
        if constexpr (sizeof(T) >= 8) {
#ifdef F2C_COMPILER_IFORT
            fprintf(fp, " %21lld", (long long)(int64_t)val);
#else
            fprintf(fp, " %20ld", (long)(int64_t)val);
#endif
        } else {
            // Sub-8-byte bare integrals: the fixed I4 field, which is the
            // same 12-column shape a declared INTEGER*4 gets above.
            // Never the 8-byte form here — its "%20lld" would mismatch the
            // (int) argument (UB; the high register bits are garbage).
            fprintf(fp, sign_plus ? " %+11d" : F2C_FMT_I4, (int)val);
        }
    } else if constexpr (std::is_floating_point_v<T>) {
        // Float/double literal fallback
        fprintf(fp, F2C_FMT_DOUBLE, (double)val);
} else if constexpr (is_common_arr<T>::value) {
    // common_arr<T,N>: print each element space-separated
    for (int _i = 0; _i < val.capacity(); _i++) {
        write_default_fp(fp, val.data()[_i], sign_plus);
    }
} else if constexpr (is_common_ref<T>::value) {
    // common_ref<T>: unwrap and print the underlying scalar
    write_default_fp(fp, static_cast<const typename T::value_type&>(val),
                     sign_plus);
} else if constexpr (is_fstring<T>::value) {
    // fstring<N>: output full width (trailing spaces preserved)
    // Strip trailing null bytes only (zeros, not spaces)
    fprintf(fp, " ");
    size_t _len = val.capacity();
    while (_len > 0 && val.data()[_len-1] == '\0') _len--;
    if (_len > 0) fwrite(val.data(), 1, _len, fp);
} else if constexpr (std::is_same_v<T, std::string> || std::is_same_v<T, const std::string>) {
    // std::string: use size(), not capacity()
    fprintf(fp, " %s", val.c_str());
} else if constexpr (has_data_and_size<T>::value) {
    // Other container-like types exposing data()/size() (e.g.
    // fstring_dyn, fortran_char): emit the content bytes.
    fprintf(fp, " ");
    size_t _sz = val.size();
    if (_sz > 0) fwrite(val.data(), 1, _sz, fp);
} else {
    // Plain struct (e.g. a Fortran derived type): list-directed output
    // has no textual form — Fortran requires a user-defined I/O routine.
    // The branch must stay instantiable because write_builder::operator,
    // selects unformatted vs list-directed at runtime (is_unformatted is
    // not a compile-time constant); a derived type never reaches it at
    // runtime (lowering only emits unformatted writes for derived types).
}
}

inline void write_end_record_fp(FILE* fp = stdout) {
    fprintf(fp, "\n");
}

// ── Write without leading space for char/string (consecutive items) ──
template<typename T>
inline void write_default_nospace_fp(FILE* fp, T val) {
    if constexpr (std::is_same_v<T, const char*> || std::is_same_v<T, char*>) {
        fprintf(fp, "%s", val);
    } else if constexpr (std::is_same_v<T, char>) {
        fprintf(fp, "%c", val);
    } else if constexpr (std::is_same_v<T, f2c_c8>) {
#ifdef F2C_COMPILER_IFORT
        std::string rs = fortran_list_real_r4((double)val.r);
        std::string is = fortran_list_real_r4((double)val.i);
#else
        constexpr int cp = 9;
        std::string rs = fortran_list_real<cp>((double)val.r);
        std::string is = fortran_list_real<cp>((double)val.i);
#endif
        size_t rs_start = rs.find_first_not_of(' ');
        size_t is_start = is.find_first_not_of(' ');
        if (rs_start != std::string::npos) rs = rs.substr(rs_start);
        if (is_start != std::string::npos) is = is.substr(is_start);
        while (!rs.empty() && rs.back() == ' ') rs.pop_back();
        while (!is.empty() && is.back() == ' ') is.pop_back();
        fprintf(fp, "(%s,%s)", rs.c_str(), is.c_str());
    } else if constexpr (std::is_same_v<T, f2c_c16>) {
        {
            std::string rs = fortran_list_real<F2C_SIGD_R8>((double)val.r);
            std::string is = fortran_list_real<F2C_SIGD_R8>((double)val.i);
            size_t rs_start = rs.find_first_not_of(' ');
            size_t is_start = is.find_first_not_of(' ');
            if (rs_start != std::string::npos) rs = rs.substr(rs_start);
            if (is_start != std::string::npos) is = is.substr(is_start);
            while (!rs.empty() && rs.back() == ' ') rs.pop_back();
            while (!is.empty() && is.back() == ' ') is.pop_back();
            fprintf(fp, "(%s,%s)", rs.c_str(), is.c_str());
        }
    } else if constexpr (std::is_same_v<T, f2c_c32>) {
        {
            std::string rs = fortran_list_real_ld(val.r);
            std::string is = fortran_list_real_ld(val.i);
            size_t rs_start = rs.find_first_not_of(' ');
            size_t is_start = is.find_first_not_of(' ');
            if (rs_start != std::string::npos) rs = rs.substr(rs_start);
            if (is_start != std::string::npos) is = is.substr(is_start);
            while (!rs.empty() && rs.back() == ' ') rs.pop_back();
            while (!is.empty() && is.back() == ' ') is.pop_back();
            fprintf(fp, "(%s,%s)", rs.c_str(), is.c_str());
        }
    } else if constexpr (std::is_same_v<T, f2c_r4>) {
        // REAL*4 (float): match ifort REAL*4 list-directed format
        std::string s = fortran_list_real_r4((double)val);
        fprintf(fp, "%s", s.c_str());
    } else if constexpr (std::is_same_v<T, bool>) {
        fprintf(fp, "%c", val ? 'T' : 'F');
    } else if constexpr (std::is_same_v<T, f2c_i1>) {
        // BYTE / INTEGER*1: same 5-char field as write_default_fp.
        fprintf(fp, " %4d", (int)val);
    } else if constexpr (std::is_same_v<T, f2c_i8>) {
        // INTEGER*8: 20-char field (matching gfortran list-directed)
        fprintf(fp, " %20ld", (long)(int64_t)val);
    } else if constexpr (std::is_integral_v<T>) {
        // Bare integral values (e.g. size_t from SIZEOF): match the target
        // compiler's list-directed field width for 8-byte integers.  ifort
        // prints a 21-digit field (" %21lld") even in i4 mode — its SIZEOF
        // returns KIND=8 there; gfortran uses 20 digits (" %20ld").
        if constexpr (sizeof(T) >= 8) {
#ifdef F2C_COMPILER_IFORT
            fprintf(fp, " %21lld", (long long)(int64_t)val);
#else
            fprintf(fp, " %20ld", (long)(int64_t)val);
#endif
        } else {
            // Same fixed-width I4 field as write_default_fp: the 8-byte
            // form's "%20lld" would mismatch the (int) argument (UB —
            // garbage output, e.g. -1 as 4294967295).
            fprintf(fp, F2C_FMT_I4, (int)val);
        }
    } else if constexpr (std::is_floating_point_v<T>) {
        fprintf(fp, F2C_FMT_DOUBLE, (double)val);
    } else if constexpr (is_common_arr<T>::value) {
        // common_arr<T,N>: print each element space-separated
        for (int _i = 0; _i < val.capacity(); _i++) {
            write_default_nospace_fp(fp, val.data()[_i]);
        }
    } else if constexpr (is_common_ref<T>::value) {
        // common_ref<T>: unwrap and print the underlying scalar
        write_default_nospace_fp(fp, static_cast<const typename T::value_type&>(val));
    } else if constexpr (is_fstring<T>::value) {
        // fstring<N>: output trimmed (trailing spaces removed)
        size_t _len = val.capacity();
        while (_len > 0 && (val.data()[_len-1] == ' ' || val.data()[_len-1] == '\0')) _len--;
        if (_len > 0) fwrite(val.data(), 1, _len, fp);
    } else if constexpr (std::is_same_v<T, std::string> || std::is_same_v<T, const std::string>) {
        fprintf(fp, "%s", val.c_str());
    } else {
        // fallback
        fwrite(val.data(), 1, val.capacity(), fp);
    }
}

// ── List-directed character output ──
// ifort wraps list-directed records at line_width columns (80) and splits
// character values mid-string onto continuation records; each continuation
// record begins with a single separator space.  gfortran wraps nothing (see
// write_builder::list_directed_wraps), so for it the value leaves as one write
// and the record ends where the statement does.  leading_space emits the item
// separator (or the carriage-control space for the first item) before the
// value.
//
// col_pos (in/out) tracks the current column, including separators.  The
// callers ask it only "is this the first column of the record?" (col_pos == 0),
// but on the wrapping path the exact column decides where a split falls.  It is
// 64-bit because an unwrapped record has no bound at all — one list item may be
// gigabytes (gap_dg_repeat_7 writes 2^31-1 characters as a single item).
inline void write_list_chars_bytes(FILE* fp, const char* data, size_t n,
                                   long long& col_pos) {
    // Embedded newlines (ACHAR(10)/Hollerith) reset the column, matching
    // the legacy const char* accounting (column = chars after last '\n').
    size_t written = 0;
    while (written < n) {
        const char* nl = static_cast<const char*>(
            memchr(data + written, '\n', n - written));
        if (!nl) break;
        size_t seg = static_cast<size_t>(nl - (data + written)) + 1;
        fwrite(data + written, 1, seg, fp);
        col_pos = 0;
        written += seg;
    }
    fwrite(data + written, 1, n - written, fp);
    col_pos += static_cast<long long>(n - written);
}

// Wraps == false: the target compiler does not wrap list-directed output, so
// the whole value is ONE record whatever its length — no chunking and no
// continuation space.
template <bool Wraps>
inline void write_list_chars_wrapped(FILE* fp, const char* data, size_t total,
                                     long long& col_pos, int line_width,
                                     bool leading_space) {
    if (leading_space) {
        fputc(' ', fp);
        col_pos += 1;
    }
    if constexpr (!Wraps) {
        write_list_chars_bytes(fp, data, total, col_pos);
        return;
    }
    size_t off = 0;
    while (off < total) {
        long long remain = static_cast<long long>(line_width) - col_pos;
        if (remain <= 0) {
            fputc('\n', fp);
            fputc(' ', fp);          // continuation-record separator
            col_pos = 1;
            remain = line_width - 1;
        }
        size_t chunk = static_cast<size_t>(remain);
        if (chunk > total - off) chunk = total - off;
        write_list_chars_bytes(fp, data + off, chunk, col_pos);
        off += chunk;
    }
}

// ═══════════════════════════════════════════════════════════════
// Unified WRITE builder — handles all Fortran WRITE variants
//
//   Fortran                              → C++
//   ────────────────────────────────────────────────────────────
//   WRITE(6, *) a, b                     → f2c::write(6), a, b;
//   WRITE(6, '(A)') 'Hello'              → f2c::write(6, "(A)"), "Hello";
//   WRITE(6, '(A)', ADVANCE='NO') 'Hi '  → f2c::write(6, "(A)").advance("NO"), "Hi ";
//   WRITE(10) a, b                       → f2c::write(10).unformatted(), a, b;
//   WRITE(6, *)                          → f2c::write(6);        // newline
//
// All variants support implied-DO via f2c::ido(...).
// ═══════════════════════════════════════════════════════════════

// ── UTF-8 character count (not byte count) ──
// Returns the number of Unicode code points (characters) in a null-terminated
// UTF-8 string. Skips continuation bytes (0x80-0xBF) to count only leading bytes.
inline int utf8_char_count(const char* s) {
    int count = 0;
    for (const char* p = s; *p; ++p) {
        // Continuation bytes have the form 10xxxxxx (0x80-0xBF); skip them
        if ((static_cast<unsigned char>(*p) & 0xC0) != 0x80)
            ++count;
    }
    return count;
}

// ── Parsed-format cache ──
// WRITE statements with the same literal format repeat constantly
// (measured: ~130k fortran_format_to_printf calls, 53 unique formats in a
// NASTRAN run).  The full per-statement parse — printf conversion plus the
// spec-vector splitting — is memoized keyed by the format text.  The parse
// is a pure function of the string, so the cached result is byte-identical
// to a fresh parse.  Bounded so generated/dynamic formats cannot grow it
// without limit.
struct ParsedFmt {
    std::string pf_full;
    std::vector<std::string> specs;
    std::vector<std::string> spec_prefixes;
    std::string trailing;
    std::string _outer_prefix;
    std::string iter_trailing;
    int nspec = 0;
    int group_break_spec = -1;
    int group_size = 0;
    int group_start_spec = -1;
    int colon_spec = -1;
    int data_spec_start = 0;
    bool has_repeat_group = false;
    // How much of `trailing` was accumulated BEFORE the colon.  The colon
    // stops format control when no item reaches it, and what that suppresses
    // is only the text from the colon onwards — the part already collected
    // ahead of it belongs to the format before the colon and is still
    // emitted (measured: a repeated group's per-iteration literal sits in
    // `trailing` ahead of the colon, and dropping the whole run lost it).
    int colon_trailing_len = 0;
    // The format carries a top-level UNLIMITED repeat group (``*(...)``).
    // Its reversion repeats the group on the SAME record (F2018 13.4.4),
    // unlike every other group's reversion.
    bool has_unlimited_group = false;
    // WHERE the colon sits in EACH literal run: one entry per
    // ``spec_prefixes`` element, holding the byte offset within that run at
    // which a colon edit descriptor appears, or -1 for a run with none.
    // ``trailing_colon`` is the same for the run after the last spec.
    //
    // ``colon_spec``/``colon_trailing_len`` above record the FIRST colon,
    // which is all a colon outside a repeated group needs.  A group repeats
    // its colon once per iteration (``(3(a,:,','))``), and the FIRST of those
    // is not the one that stops format control: when the I/O list ends after
    // an item in a LATER iteration it is THAT iteration's colon that
    // terminates it, so the run following it belongs to no record.  Measured
    // with two items under ``(3(a,:,','))``: the run after the second
    // iteration's colon was emitted and the record read "X,Y," where gfortran
    // writes "X,Y" (gap_dg_substr_4).
    //
    // Appended at the END so every existing positional aggregate
    // initialization of ParsedFmt keeps its meaning.
    std::vector<int> spec_prefix_colons;
    int trailing_colon = -1;
    // The format is MALFORMED, i.e. gfortran rejects it as an ERROR CONDITION
    // of the statement (5006) rather than editing anything with it — see
    // fortran_format_to_printf's invalid_out.  Memoized with the parse
    // because it is a pure function of the format text.
    bool invalid = false;
};

namespace detail {
    inline std::mutex& fmt_cache_mutex() { static std::mutex m; return m; }
    inline std::unordered_map<std::string, ParsedFmt>& fmt_cache() {
        static std::unordered_map<std::string, ParsedFmt> c; return c;
    }
    // The write_builder and sprintf_builder parses differ for group markers
    // (\x02-\x07: write_builder treats them as group boundaries, sprintf
    // as literal text), so the cache key carries the parse mode.
    // fmt_parse_cache_find runs once per WRITE statement (each write_builder
    // does exactly one lookup on first value), so building a fresh heap
    // std::string key every statement costs one malloc+free per statement
    // (measured: 31 B/statement in a 400k-WRITE formatted-output repro).  A
    // thread_local scratch buffer reused across lookups removes that: the
    // key is only needed transiently inside the map find/emplace.
    inline std::string& fmt_cache_key(int mode, const char* fmt) {
        thread_local std::string k;
        k.clear();
        k += char('0' + mode); k += '\n'; k += fmt ? fmt : "";
        return k;
    }
}
inline bool fmt_parse_cache_try_get(int mode, const char* fmt, ParsedFmt& out) {
    if (!fmt) return false;
    std::lock_guard<std::mutex> lg(detail::fmt_cache_mutex());
    auto it = detail::fmt_cache().find(detail::fmt_cache_key(mode, fmt));
    if (it == detail::fmt_cache().end()) return false;
    out = it->second;
    return true;
}
// Return a pointer to the cached ParsedFmt for *fmt* (or nullptr).  The
// unordered_map is node-based and never erases, so the returned pointer
// stays valid for the process lifetime once stored.  Callers use this to
// reference the immutable parsed vectors without deep-copying them per
// statement (see write_builder::_specs/_prefixes).
inline const ParsedFmt* fmt_parse_cache_find(int mode, const char* fmt) {
    if (!fmt) return nullptr;
    std::lock_guard<std::mutex> lg(detail::fmt_cache_mutex());
    auto it = detail::fmt_cache().find(detail::fmt_cache_key(mode, fmt));
    if (it == detail::fmt_cache().end()) return nullptr;
    return &it->second;
}
inline void fmt_parse_cache_store(int mode, const char* fmt, const ParsedFmt& in) {
    if (!fmt) return;
    std::lock_guard<std::mutex> lg(detail::fmt_cache_mutex());
    if (detail::fmt_cache().size() < 4096)
        detail::fmt_cache().emplace(detail::fmt_cache_key(mode, fmt), in);
}

// ── No-data literal output cache ─────────────────────────────
// A formatted WRITE with NO data items (only literal text / X / / / $
// in the format) emits bytes that are a pure function of the format
// string.  The destructor's no-data path used to re-run the full
// fortran_format_to_printf + specifier-strip on EVERY statement —
// measured 10% of a pure-literal-WRITE hot loop, and the char-at-a-time
// _emit_fmt_text another ~24%.  Memoize the cleaned literal bytes (the
// final text including record-break '\n's and surviving X-spaces) by
// format string so a repeated WRITE('...') costs one map lookup + one
// bulk fwrite instead of a per-statement parse + per-char emission.
namespace detail {
    inline std::unordered_map<std::string, std::string>& literal_cache() {
        static std::unordered_map<std::string, std::string> c; return c;
    }
    inline std::mutex& literal_cache_mutex() { static std::mutex m; return m; }
    // Thread-local scratch so the transient lookup key costs no heap
    // alloc per statement (mirrors fmt_cache_key).
    inline std::string& literal_cache_key(const char* fmt) {
        thread_local std::string k;
        k.clear();
        k += fmt ? fmt : "";
        return k;
    }
    // True when *bytes* carries no \x08 (tab/positioning) or \x01
    // (data-descriptor) markers — i.e. it is pure literal text/record
    // breaks and can be bulk-written verbatim.  The per-char emit path is
    // only required when a positioning marker must consult the current
    // column (never for pure literals, where no tab is ever pending).
    inline bool literal_bytes_are_pure(const std::string& bytes) {
        return bytes.find('\x08') == std::string::npos &&
               bytes.find('\x01') == std::string::npos;
    }
}

// Parse + clean a no-data format into its final literal bytes (ONCE).
// Mirrors the destructor's historical inline logic exactly so the cached
// output is byte-identical to a fresh per-statement parse:
//   fortran_format_to_printf → drop trailing \n/\r → strip \x02..\x07
//   group markers and any printf %-specifiers (unfilled data descriptors).
inline std::string no_data_literal_bytes(const char* fmt) {
    std::string pf_full = fortran_format_to_printf(fmt);
    while (!pf_full.empty() && (pf_full.back() == '\n' || pf_full.back() == '\r'))
        pf_full.pop_back();
    std::string clean;
    for (size_t _i = 0; _i < pf_full.size(); ) {
        char c = pf_full[_i];
        // A POSITIONING marker (0x08 + op + digits) is one unit and is copied
        // WHOLE.  It must survive this strip: the marker is resolved at output
        // time against the current column, so dropping it silently loses the
        // blanks (and `literal_bytes_are_pure` below is what tells a caller
        // this byte string still needs the per-char emit path).
        //
        // Copying the INTRODUCER while letting the digit loop fall through to
        // the `%`-stripping arm is what broke `(29X,'6x6 Rigid')`: the marker's
        // own digits ran into the literal's leading `6`, so `R29` + `6x6`
        // became `R296x6` — column 296 and the literal's first character
        // eaten.  Measured on MYSTRAN, where GPWG's
        // `(29X,'6x6 Rigid body mass matrix ...')` printed `x6 Rigid ...` and
        // failed 151 benchmark cases on that one line.
        if (static_cast<unsigned char>(c) == 0x08) {
            clean += c;            // the marker's introducer
            _i++;
            if (_i < pf_full.size()) {
                clean += pf_full[_i];   // op: T / L / R
                _i++;
            }
            while (_i < pf_full.size() && pf_full[_i] >= '0'
                   && pf_full[_i] <= '9') {
                clean += pf_full[_i];
                _i++;
            }
            // Keep the terminator with the marker so the reader can tell where
            // the column ends — see _FMT_MARK_END.
            if (_i < pf_full.size()
                    && static_cast<unsigned char>(pf_full[_i]) == 0x09) {
                clean += pf_full[_i];
                _i++;
            }
            continue;
        }
        if (c == '\x02' || c == '\x03' || c == '\x04' || c == '\x05' ||
            c == '\x06' || c == '\x07') {
            _i++;
        } else if (c == '%') {
            if (_i + 1 < pf_full.size() && pf_full[_i + 1] == '%') {
                clean += '%';
                _i += 2;
            } else {
                _i++;
                while (_i < pf_full.size() && (pf_full[_i] == '-' || pf_full[_i] == '+' ||
                       pf_full[_i] == ' ' || pf_full[_i] == '#' || pf_full[_i] == '0'))
                    _i++;
                while (_i < pf_full.size() && pf_full[_i] >= '0' && pf_full[_i] <= '9')
                    _i++;
                if (_i < pf_full.size() && pf_full[_i] == '.') {
                    _i++;
                    while (_i < pf_full.size() && pf_full[_i] >= '0' && pf_full[_i] <= '9')
                        _i++;
                }
                if (_i < pf_full.size() && std::isalpha((unsigned char)pf_full[_i]))
                    _i++;
            }
        } else {
            clean += c;
            _i++;
        }
    }
    return clean;
}

// Fetch (computing + caching on first call) the no-data literal bytes for
// *fmt*.  Returns a pointer to the immutable cached string (the map never
// erases, so the pointer stays valid for the process lifetime).
const std::string* no_data_literal_cached(const char* fmt);
#if !defined(F2C_RT_EXTERN_DECL)
F2C_RT_INLINE const std::string* no_data_literal_cached(const char* fmt) {
    if (!fmt) return nullptr;
    {
        std::lock_guard<std::mutex> lg(detail::literal_cache_mutex());
        auto& key = detail::literal_cache_key(fmt);
        auto it = detail::literal_cache().find(key);
        if (it != detail::literal_cache().end()) return &it->second;
    }
    // Compute outside the lock (fortran_format_to_printf is not re-entrant
    // safe to hold the map lock across on a cold miss), then store.
    std::string bytes = no_data_literal_bytes(fmt);
    std::lock_guard<std::mutex> lg(detail::literal_cache_mutex());
    if (detail::literal_cache().size() < 4096) {
        auto r = detail::literal_cache().emplace(fmt ? fmt : "", std::move(bytes));
        return &r.first->second;
    }
    return nullptr;
}
#endif

// Scalar Fortran CHARACTER format operands carrying explicit length
// (`_sptr` / `_slen`).  Materializing a bounded NUL-terminated copy
// prevents implicit `operator const char*()` / raw `.data()` overruns.
template<typename T>
struct _is_scalar_char_fmt : std::bool_constant<
    is_fstring_like_v<T> || std::is_same_v<T, fortran_char>
    || std::is_same_v<T, std::string>> {};
template<typename T>
struct _is_scalar_char_fmt<common_ref<T>>
    : _is_scalar_char_fmt<std::decay_t<T>> {};
template<typename T>
struct _is_scalar_char_fmt<scalar_ptr<T>>
    : _is_scalar_char_fmt<std::decay_t<T>> {};

template<typename T>
inline constexpr bool _is_scalar_char_fmt_v =
    _is_scalar_char_fmt<std::decay_t<T>>::value;

template<typename Fmt,
         std::enable_if_t<_is_scalar_char_fmt_v<Fmt>, int> = 0>
inline std::string _materialize_char_fmt(const Fmt& s) {
    const char* p = _sptr(s);
    size_t n = _slen(s);
    if (!p || n == 0) return std::string();
    while (n > 0 && p[n - 1] == ' ') --n;
    return std::string(p, n);
}

struct write_builder {
    FILE* fp;
    FILE* _real_fp = nullptr;   // pre-batching fp (memstream flush target)
    bool _batched = false;      // fp currently points at the shared memstream
    int unit_num = 0;
    const char* fmt = nullptr;          // nullptr → list-directed
    std::string _owned_fmt;
    bool _fmt_owned = false;
    const char* advance_val = "YES";
    bool is_unformatted = false;
    bool fmt_parsed = false;             // have we parsed fmt into specs yet?


    // ── List-directed state ──
    bool first = true;
    bool prev_char = false;
    int item_index = 0;                 // for consuming format specifiers in order
    // Current column of the list-directed record.  64-bit: a record the target
    // compiler does not wrap is unbounded (a single list item may be
    // gigabytes), and a 32-bit counter would overflow on exactly the case the
    // no-wrap rule has to serve.
    long long col_pos = 0;              // current column position
#ifdef F2C_COMPILER_IFORT
    // ifort wraps list-directed records at a fixed 80 columns — a behaviour
    // fact of the target compiler, not a tunable.
    static constexpr int line_width = 80;  // ifort default: 80 cols
    static constexpr bool list_directed_wraps = true;
#else
    // gfortran does NOT wrap external list-directed output.  A record is
    // exactly as long as the WRITE statement's output list makes it: measured
    // on the reference compiler, a 3000-element REAL array is ONE
    // 51000-character record and a 20000-element array one of 340000.  A
    // RECL= on a formatted sequential connection is not a wrap width either —
    // exceeding it raises "End of record", it does not continue the record.
    // So no width exists for a column to be compared against, and every wrap
    // site is compiled out (list_directed_wraps == false): a record ends only
    // where the statement does.  line_width is accordingly UNREAD on this
    // branch; 0 is deliberately the loud sentinel — an unguarded wrap
    // comparison against 0 fires at every column instead of silently accepting
    // a wrong width.
    static constexpr int line_width = 0;
    static constexpr bool list_directed_wraps = false;
#endif

    // ── Parsed format state ──
    std::string pf_full;                 // full printf format string
    std::vector<std::string> specs;      // one entry per data descriptor
    std::vector<std::string> spec_prefixes;  // literal text before each %
    // On a format-cache hit, _cached_fmt points at the immutable cache entry
    // and specs/spec_prefixes stay EMPTY — reads go through _specs()/_prefixes()
    // so the per-statement vector<string> deep copy is avoided.  The cache
    // map is node-stable (never erases), so the pointer stays valid.  Set only
    // on the hit path; the miss path fills the owned vectors as before.
    const ParsedFmt* _cached_fmt = nullptr;
    const std::vector<std::string>& _specs() const {
        return _cached_fmt ? _cached_fmt->specs : specs;
    }
    const std::vector<std::string>& _prefixes() const {
        return _cached_fmt ? _cached_fmt->spec_prefixes : spec_prefixes;
    }
    int nspec = 0;
    bool _fmt_no_data = false;           // format parsed in destructor (no data items)
    bool _no_data_pure = false;          // cleaned bytes carry no \x08/\x01 (bulk-writable)
    std::string trailing;                // literal text after last spec
    bool trailing_emitted = false;       // trailing has been output during a wrap
    bool ever_wrapped = false;           // true if any format wrap-around occurred
    int data_spec_start = 0;             // first non-prefix data spec for wrap-around
    bool skip_prefix = false;            // suppress prefix output during wrap
    // Group tracking for format reversion with repeat counts
    std::string _outer_prefix;           // prefix before the reversion group (for reversion stripping)
    int group_break_spec = -1;           // spec index of the LAST reversion group
    bool has_repeat_group = false;       // true if any \x02 (repeat>1 group) was seen
    bool has_unlimited_group = false;    // the format has a ``*(...)`` group
    // The format carries a top-level `$` control.  It is NOT the same thing as
    // ADVANCE='NO': `$` suppresses the record terminator EVERYWHERE in the
    // statement, including the break format reversion would otherwise take
    // (F2018 13.4.3).  Measured on gfortran 15.2: ``write(10,'(i3,$)')
    // 2,3,4,5`` leaves ONE record "  2  3  4  5", while the same statement
    // with ADVANCE='NO' leaves four (gap_dg_dollar_edit_descriptor_4).
    bool _dollar_control = false;
    int group_start_spec = -1;           // spec index of the LAST group start (for wrap)
    int group_size = 0;                  // specs per group iteration
    std::string iter_trailing;           // trailing text emitted after each complete iteration
    // Colon tracking: colon_spec is the spec index AFTER a ':' position.
    // colon_satisfied = true if items arrived and consumed that spec.
    int colon_spec = -1;
    bool colon_satisfied = false;
    // How much of `trailing` precedes the colon (see ParsedFmt).
    int colon_trailing_len = 0;
    // Per-run colon offsets (see ParsedFmt's ``spec_prefix_colons``).
    std::vector<int> spec_prefix_colons;
    int trailing_colon = -1;

    // ── Position edit descriptors (Tn/TLn/TRn) ──
    // T/TL/TR are encoded by fortran_format_to_printf as control markers
    // (\x08 + 'T'/'L'/'R' + column) inside the literal prefix text.  They are
    // resolved lazily at OUTPUT time because the current column depends on the
    // runtime width of values written so far.  Pending tab position (0-based
    // column, -1 = none) is consumed by the next emitted character (prefix
    // literal, value, or trailing text); a record-ending newline cancels it
    // (gfortran: FORMAT(I1,T80) outputs "1", no 79 trailing blanks).
    int _fmt_tab_col = -1;             // pending target column (0-based), -1 none
    long _fmt_line_base = 0;           // memstream offset of current record start
    long _ms_high_water = 0;           // max memstream offset before tab overwrite
    // Byte count the last _flush_batched() wrote to the real FILE* (the
    // memstream's high-water length).  The formatted finalize fast path
    // adds this to UnitInfo::fmt_append_pos to track the file offset in
    // userspace, avoiding a per-statement ftell()/fflush().
    size_t _last_flush_len = 0;
    // A non-advancing WRITE that left the cursor INSIDE the record (a Tn
    // overwrite): the file position after the flush is the cursor, and the
    // record's bytes past it are already written.  -1 = not this statement.
    long _nonadv_cursor = -1;
    size_t _nonadv_len = 0;

    // ── IOSTAT ──
    iostat_var iostat_ptr;
    // ── IOMSG= (F2018 R1213) ──
    iomsg_var iomsg_ptr;
    // The statement was refused before any transfer (REC= on a STREAM
    // connection, a record longer than the DIRECT RECL): the destructor
    // reports its own code and message, and no data is written.
    bool _rejected = false;
    int _reject_code = 0;
    const char* _reject_msg = nullptr;

    // ── Error tracking (for err= branches) ──
    bool write_error = false;
    bool ok() const { return !write_error && !_rejected; }
    // No end-of-file condition exists on a WRITE, so END= (which a WRITE
    // may carry for symmetry) never transfers; spelled as the same query a
    // READ answers so the emitter's branch is statement-independent.
    bool was_eof() const { return false; }

    // ── Direct access ──
    int rec_num = 0;
    bool direct_seek_done = false;   // track whether we've already seeked to record

    // ── Unformatted record markers ──
    long _unformatted_data_start = -1;  // ftell at start of unformatted record data (after header marker)
    // Offset of the current record's header-marker placeholder inside the
    // unit's user-space buffer (UnitInfo::unf_buf); -1 = unbuffered path
    // (direct/stream access, and formatted mode).  Sequential-UNFORMATTED
    // units — adopted / Fortran-registered ones included — assemble records
    // in the buffer (see _unf_use_buffer).
    long _unf_record_start = -1;
    // Flush threshold for the user-space unformatted record buffer
    // (mirrors libgfortran's GFORTRAN_UNFORMATTED_BUFFER_SIZE default).
    static constexpr size_t _unf_buf_cap = 1 << 16;  // 64 KiB

    bool _moved_out = false;  // true after move construction — destructor skips file ops
    bool _suppressed = false;  // nested write (depth>1) — suppress output per ifort convention
    // Bytes transferred into the current DIRECT record (each direct WRITE
    // seeks to its own record, so this is per statement).
    long _unf_direct_written = 0;

    bool _is_stream() const {
        if (unit_num <= 0) return false;
        try { return units().get_info(unit_num).is_stream; }
        catch (...) { return false; }
    }

    // ── Per-statement output batching (open_memstream) ──
    // Formatted sequential WRITEs accumulate into a memory stream and are
    // flushed to the real fp in ONE fwrite at statement end.  The unit
    // stream itself stays unbuffered — its file offset is shared with the
    // gfortran runtime (see _sync_fortran_unit), so buffering the FILE*
    // would let a later Fortran write hit disk before earlier C++ output.
    // Batching the whole statement keeps the write order exact while
    // replacing N per-value write() syscalls with one per statement.
    // Unformatted / direct-access builders disable batching (they need
    // live fseek/ftell on the real file).
    // Common write-constructor body.  All three constructors run the same
    // sequence: depth tracking, write-access check, nested-write batch
    // flush, then (formatted only — unformatted accumulates) land any
    // buffered unformatted records and start statement batching.  is_unformatted
    // is set by the init list before this runs (default false for ctors 1/2,
    // from the uf param for ctor 3), so the formatted gate reads uniformly.
    void _init_write_builder();

    void _maybe_start_batching() {
        // A DIRECT statement is excluded: its records are FIXED-length slots
        // in the file, so each format record break must pad the current slot
        // and seek to the next one (see _fmt_end_record) — a memstream of
        // newline-separated text cannot express that.
        //
        // The DEFINED-I/O internal unit is excluded for a different reason:
        // its transfer is not delivered to a stream at all.  The statement's
        // bytes must reach the running procedure's FRAME (``internal_io_end``
        // reads ``fr->text``), and that handoff lives in the destructor's
        // ``unit_num == internal_unit_number`` arm — which a batched
        // statement never reaches, because ``_flush_batched`` writes to the
        // destination and returns.  Batching here therefore produced a
        // statement that formatted correctly and delivered NOTHING:
        // ``write (buffer, '(dt)') a`` left the internal file blank and the
        // program stopped on its own assertion (measured: gap_dg_pr107872,
        // whose write_t recursion and data line both vanished — the frame's
        // ``text`` was 0 bytes at ``internal_io_end``).
        if (fp && !_batched && !write_error && !_suppressed && rec_num == 0 &&
            !active_batched_write && unit_num != internal_unit_number) {
            FILE* ms = _f2c_batch_ms.acquire();
            if (ms) {
                _real_fp = fp; fp = ms; _batched = true;
                active_batched_write = this;
            }
        }
    }
    void _flush_batched() {
        if (_batched) {
            fflush(fp);   // updates the shared stream's size/buf in place
            // A Tn overwrite may have retreated the memstream write position
            // (fseek in _fmt_resolve_tab); the buffer still holds the full
            // record up to _ms_high_water, so emit that many bytes.
            size_t out_len = _f2c_batch_ms.size;
            if ((long)out_len < _ms_high_water) out_len = (size_t)_ms_high_water;
            _last_flush_len = out_len;
            if (_real_fp && _f2c_batch_ms.buf && out_len > 0)
                fwrite(_f2c_batch_ms.buf, 1, out_len, _real_fp);
            // Reuse: keep the stream open for the next statement; reset
            // length so a discarded statement can never re-emit stale bytes.
            _f2c_batch_ms.release();
            rewind(fp);
            fflush(fp);
            fp = _real_fp; _real_fp = nullptr;
            _batched = false;
            _ms_high_water = 0;
            if (active_batched_write == this) active_batched_write = nullptr;
        } else {
            _last_flush_len = 0;
        }
    }
    void _discard_batching() {
        if (_batched) {
            // Reuse: rewind instead of fclose — the statement's bytes are
            // dropped because the stream is rewound (length back to 0).
            _f2c_batch_ms.release();
            rewind(fp);
            fp = _real_fp; _real_fp = nullptr;
            _batched = false;
            if (active_batched_write == this) active_batched_write = nullptr;
        }
    }
    FILE* _take_fp() {
        if (_batched) _flush_batched();
        return fp;
    }

    // ── Formatted constructor ──
    write_builder(FILE* f, const char* fm, int u = 0) : fp(f), unit_num(u), fmt(fm) {
        // Check if the format contains a TOP-LEVEL $ (the legacy F77
        // "suppress trailing newline" control).  A $ inside a quoted
        // character literal (e.g. 'AAA $') or inside a Hollerith constant
        // (e.g. 1h$) is an ordinary character and does not suppress the
        // newline — see format_has_dollar_control.
        if (fm && format_has_dollar_control(fm)) {
            advance_val = "NO";
            _dollar_control = true;
        }
        _init_write_builder();
    }
    write_builder(FILE* f, std::string&& fm, int u = 0)
        : fp(f), unit_num(u), fmt(nullptr),
          _owned_fmt(std::move(fm)), _fmt_owned(true) {
        fmt = _owned_fmt.c_str();
        if (format_has_dollar_control(fmt)) {
            advance_val = "NO";
            _dollar_control = true;
        }
        _init_write_builder();
    }

    // ── List-directed constructor ──
    explicit write_builder(FILE* f, int u = 0) : fp(f), unit_num(u) {
        _init_write_builder();
        // A NON-ADVANCING list-directed piece left its record open AND left
        // the value separator unwritten (it wrote it at the end, which only
        // a terminating transfer owes).  This statement continues that
        // record, so it owes the separator FIRST — one per record, exactly
        // as if the whole thing had been one statement (F2018 12.6.5.2: the
        // separator separates adjacent values).
        if (f && _take_pending_separator(u)) fputc(' ', f);
    }

    // ── List-directed constructor (with unformatted flag) ──
    explicit write_builder(FILE* f, int u, bool uf) : fp(f), unit_num(u), is_unformatted(uf) {
        _init_write_builder();
    }

    write_builder(const write_builder&) = delete;
    write_builder& operator=(const write_builder&) = delete;

    // ── Move constructor ──
    write_builder(write_builder&& other) noexcept
        : fp(other._take_fp()), unit_num(other.unit_num), fmt(other.fmt),
          _owned_fmt(std::move(other._owned_fmt)), _fmt_owned(other._fmt_owned),
          advance_val(other.advance_val), is_unformatted(other.is_unformatted),
          fmt_parsed(other.fmt_parsed),
          first(other.first), prev_char(other.prev_char),
          item_index(other.item_index), col_pos(other.col_pos),
          pf_full(std::move(other.pf_full)),
          specs(std::move(other.specs)),
          spec_prefixes(std::move(other.spec_prefixes)),
          nspec(other.nspec), _fmt_no_data(other._fmt_no_data),
          trailing(std::move(other.trailing)),
          trailing_emitted(other.trailing_emitted),
          ever_wrapped(other.ever_wrapped),
          data_spec_start(other.data_spec_start),
          skip_prefix(other.skip_prefix),
          _outer_prefix(std::move(other._outer_prefix)),
          group_break_spec(other.group_break_spec),
          has_repeat_group(other.has_repeat_group),
          _dollar_control(other._dollar_control),
          group_start_spec(other.group_start_spec),
          group_size(other.group_size),
          iter_trailing(std::move(other.iter_trailing)),
          iostat_ptr(other.iostat_ptr),
          iomsg_ptr(other.iomsg_ptr),
          _rejected(other._rejected),
          _reject_code(other._reject_code),
          _reject_msg(other._reject_msg),
          write_error(other.write_error),
          rec_num(other.rec_num),
          direct_seek_done(other.direct_seek_done),
          _unformatted_data_start(other._unformatted_data_start),
          _unf_record_start(other._unf_record_start),
          _suppressed(other._suppressed)
    {
        // Mark source as moved-out so its destructor won't do file I/O
        if (_fmt_owned) fmt = _owned_fmt.c_str();
        other._fmt_owned = false;
        other.fp = nullptr;
        other._moved_out = true;
        other.iostat_ptr = {};
    }

    // ── Chainable options ──
    write_builder& advance(const char* v) { advance_val = v; return *this; }
    // Whether this transfer ENDS its record.  One statement of the rule, so
    // the list-directed and formatted arms cannot disagree about it.
    // The separator a continuing list-directed record still owes, held on
    // the UNIT because the record outlives the builder that wrote it.
    static bool _take_pending_separator(int u) {
        if (u <= 0) return false;
        try {
            UnitManager& U = units();
            auto& info = U.get_info(u);
            const bool owed = info.sep_pending;
            info.sep_pending = false;
            return owed;
        } catch (...) { return false; }
    }
    // Remember one, on the unit that will continue the record.
    void _owe_separator() {
        if (unit_num <= 0) return;
        try { units().get_info(unit_num).sep_pending = true; } catch (...) {}
    }
    bool _advancing() const {
        return !advance_val || std::strcmp(advance_val, "NO") != 0;
    }
    write_builder& unformatted()          { _discard_batching(); is_unformatted = true; return *this; }
    template<typename T>
    write_builder& iostat(T& v) { iostat_ptr.bind(v); return *this; }
    // IOMSG= (F2018 R1213): the statement defines it to the message for the
    // error condition it met.
    template<typename S>
    write_builder& iomsg(S& s) {
        iomsg_ptr.bind(s.data(), (size_t)s.capacity());
        return *this;
    }
    write_builder& rec(int r) {
        _discard_batching();
        rec_num = r;
        // A STREAM connection has no record numbers (F2018 12.5.3.1).
        // Refuse the statement instead of writing at a bogus offset.
        if (r != 0 && _is_stream()) {
            _rejected = true;
            _reject_code = 5001;
            _reject_msg = "Record number not allowed for stream access "
                          "data transfer";
        }
        return *this;
    }
    // POS= on a WRITE (F2018 12.6.2.2): a stream connection is positioned at
    // the 1-based offset BEFORE the transfer, and a WRITE with no data items
    // still leaves the connection there — gfortran answers INQUIRE(POS=) ==
    // n after ``WRITE(u, POS=n)`` (measured).  Same 1-based → 0-based seek as
    // read_builder::pos.  Batching must go: the memstream is a private copy
    // of the record and cannot carry a seek into the real file.
    write_builder& pos(f2c_i4 p) {
        _discard_batching();
        if (fp && p > 0) { fseeko(fp, (off_t)(p - 1), SEEK_SET); clearerr(fp); }
        return *this;
    }
    write_builder& pos(f2c_i8 p) {
        _discard_batching();
        if (fp && p > 0) { fseeko(fp, (off_t)(p - 1), SEEK_SET); clearerr(fp); }
        return *this;
    }

    // ── Sequential-unformatted record buffering ──
    // Records for sequential (non-direct, non-stream) UNFORMATTED units NOT
    // shared with the Fortran runtime accumulate in the unit's user-space
    // buffer (UnitInfo::unf_buf) instead of hitting the FILE* per record.
    // This mirrors libgfortran's unformatted buffering: marker layout is
    // maintained in memory and a single fwrite+fflush lands at a sync
    // point (buffer overflow / CLOSE / REWIND / READ switch, ...).
    // Adopted or Fortran-registered units ALSO use the buffer — the
    // record is assembled in memory (no per-record fseeko/ftruncate) and
    // then landed immediately at record completion (see
    // _unformatted_end_record), so a Fortran CLOSE/READ on its own
    // connection still observes every completed record.  Previously these
    // units kept the per-record syscall path ("the Fortran runtime may
    // read at any moment") — WRITE_MATRIX_1 on a Fortran-opened unit
    // measured System 48s / 86s wall for 15M records vs 1.3s Fortran.
    // Whether sequential-unformatted writes on this unit accumulate in the
    // user-space buffer (UnitInfo::unf_buf) and land at sync points, instead
    // of one syscall per record.  Single authority for this decision: keys
    // only on a positive unit number and access==SEQUENTIAL.  It does NOT
    // consult registered_with_fortran — that field gates the runtime
    // position pull/push and close+reopen resync (see sync_position_from_
    // fortran), not buffering.  Registered (mixed-build) units buffer the
    // same way pure-C++ units do; the pull/push keeps the Fortran runtime's
    // second connection coherent with the buffered bytes.
    bool _unf_use_buffer() {
        if (unit_num <= 0) return false;
        try {
            auto& _i = units().get_info(unit_num);
            if (!_i.is_sequential) return false;
            return true;
        } catch (...) { return false; }
    }

    // Append raw bytes of the current record.  Buffered units append to
    // the unit buffer (growing it for records larger than the flush
    // threshold — a record must never straddle the buffer/file boundary,
    // since its header marker is fixed up in memory); unbuffered units
    // fwrite straight to the stream as before.
    void _unf_append_bytes(const void* data, size_t size) {
        if (size == 0) return;
        UnitManager& U = units();
        if (_unf_record_start < 0) {
            // DIRECT access: the record is FIXED-length, so a transfer that
            // does not fit is refused (gfortran 5015) instead of running
            // into the next record.  The check has to happen HERE, not in
            // the destructor: a statement with ERR= tests ok() before the
            // temporary is destroyed.
            if (rec_num != 0 && !write_error) {
                long recl = 0;
                try { recl = (long)U.get_info(unit_num).recl; }
                catch (...) {}
                if (recl > 0
                        && _unf_direct_written + (long)size > recl) {
                    write_error = true;
#ifdef F2C_COMPILER_IFORT
                    iostat_ptr.assign(36);
#else
                    iostat_ptr.assign(5015);
#endif
                    iomsg_ptr.assign(
                        "Write exceeds length of DIRECT access record");
                    return;
                }
                _unf_direct_written += (long)size;
            }
            fwrite(data, 1, size, fp);
            return;
        }
        auto& info = U.get_info(unit_num);
        const char* p = static_cast<const char*>(data);
        info.unf_buf.insert(info.unf_buf.end(), p, p + size);
    }

    // ── Begin an unformatted record: write header marker (4-byte length placeholder) ──
    void _unformatted_begin_record() {
        if (_unformatted_data_start >= 0) return;  // already started
        if (!fp) return;
        if (rec_num != 0) {
            // DIRECT access has no record markers; the record slot is
            // entered ONCE per statement.  _unformatted_data_start stays -1
            // on this path (nothing was begun), so it cannot guard the seek:
            // every data item called this and re-seeking put the next item
            // back at the record start, silently OVERWRITING the previous
            // one (measured: writing three sections into record 3 left only
            // the last section's bytes — gap_dg_direct_io_10).
            if (!direct_seek_done) { _seek_to_record(); direct_seek_done = true; }
            return;
        }
        _seek_to_record();  // no-op for sequential, which has no record numbers
        if (_is_stream()) { _unformatted_data_start = ftell(fp); if (_unformatted_data_start < 0) _unformatted_data_start = 0; return; }
        if (_unf_use_buffer()) {
            UnitManager& U = units();
            auto& info = U.get_info(unit_num);
            // Flush only at record boundaries: a partially assembled record
            // must never straddle the buffer/file boundary (its header
            // marker fixup happens in memory).  Oversized records simply
            // grow the buffer.
            if (info.unf_buf.size() + sizeof(int32_t) > _unf_buf_cap)
                U.flush_unf_buf(unit_num);
            if (info.unf_buf.empty()) {
                long _pos = ftell(fp);
                info.unf_buf_file_pos = (_pos < 0) ? 0 : _pos;
            }
            _unf_record_start = (long)info.unf_buf.size();
            int32_t _zero = 0;
            const char* _zp = reinterpret_cast<const char*>(&_zero);
            info.unf_buf.insert(info.unf_buf.end(), _zp, _zp + sizeof(int32_t));
            _unformatted_data_start = _unf_record_start + (long)sizeof(int32_t);
            info.unf_record_active = true;  // half record in flight: no flush
            return;
        }
        int32_t _zero = 0;
        fwrite(&_zero, sizeof(int32_t), 1, fp);     // placeholder header marker
        _unformatted_data_start = ftell(fp);
        if (_unformatted_data_start < 0) _unformatted_data_start = 0;
    }

    // ── Write a Fortran Fw.d formatted real with overflow detection ──
    // ifort behavior: Fw.d right-justifies the signed number (including '-'
    // for negative) in a field of width w, padded with leading spaces.
    // No leading blank is added for positive values.
    // If the signed representation exceeds w, output w asterisks.
    static void _write_fortran_real(FILE* fp, const char* fmt_spec, double val) {
        // Parse the printf-style spec (e.g. "%8.3f") inline — this runs once
        // per VALUE (write_one_fmt dispatches here for every Fw.d real), so a
        // full sscanf() on the cached spec string is measurable overhead (the
        // spec text is identical every time).  A hand digit scan mirrors
        // _write_fortran_int below and avoids the libc scanf machinery.
        int w = 0, d = 6;
        bool plus = false;
        if (fmt_spec && fmt_spec[0] == '%') {
            const char* p = fmt_spec + 1;
            // The '+' flag carries the SP sign-control descriptor, already
            // resolved into this spec by the format parser.  This function
            // rebuilds the field with %*.*f, so the flag must be re-emitted —
            // dropping it silently undid '(SP,F8.2)' (round-25 audit, F3).
            if (*p == '+') { plus = true; p++; }
            while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
            if (*p == '.') { p++; d = 0; while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); p++; } }
        }
        if (w <= 0) w = 12;
        if (d < 0) d = 6;
        // A non-finite value has no digits to F-edit: gfortran writes a
        // right-justified character string instead — the sign, then
        // 'Infinity' when the field holds it, else 'Inf', else asterisks;
        // and NaN, always without a sign (libc prints "-nan" for a
        // negative-signed NaN, a sign gfortran never emits).  This mirrors
        // the marker path's editing for E/D/G (round-26 follow-up, R26-11);
        // F's effective width is the field width w itself, since F has no
        // minimum-digits rule to clamp.
        if (std::isnan(val) || std::isinf(val)) {
            std::string txt = fortran_nonfinite_text(val, w);
            fwrite(txt.data(), 1, txt.size(), fp);
            return;
        }
        // Negative zero: the sign belongs to the target compiler, not to
        // libc — see target_zero_sign.
        val = target_zero_sign(val);
        // '+' widens the field by one digit for a positive value, so the
        // sign-aware field is w, not w+1 — %+*.*f does that itself.
        const char* _sign = plus ? "+" : "";
        char buf[160];
        if (w >= (int)sizeof(buf)) {
            // Very wide field: the padded output cannot fit the stack buffer.
            // Format the digits only (%.*f is bounded by the digit count) and
            // emit the leading-space padding separately — no width bound.
            // Fw.0 keeps the decimal point (F2018 13.7.2.3.2): `#` forces it.
            int n = std::snprintf(
                buf, sizeof(buf),
                plus ? (d == 0 ? "%+#.*f" : "%+.*f")
                     : (d == 0 ? "%#.*f" : "%.*f"),
                d, val);
            if (n < 0) return;
            if (n > w) {
                for (int i = 0; i < w; i++) fputc('*', fp);
            } else {
                for (int i = n; i < w; i++) fputc(' ', fp);
                fwrite(buf, 1, (size_t)n, fp);
            }
        } else {
            // Common case: "%*.*f" right-justifies with leading spaces in one
            // call (the Fortran Fw.d rule), producing the whole field, so the
            // pad-then-digits two-step collapses into one snprintf + one
            // fwrite.  Fw.0 keeps the decimal point (F2018 13.7.2.3.2), which
            // printf's `#` flag guarantees.
            std::string _ff = "%";
            if (d == 0) _ff += '#';
            _ff += _sign;
            _ff += "*.*f";
            int n = std::snprintf(buf, sizeof(buf), _ff.c_str(), w, d, val);
            if (n < 0) return;
            if (n > w) {
                for (int i = 0; i < w; i++) fputc('*', fp);
            } else {
                fwrite(buf, 1, (size_t)n, fp);
            }
        }
    }

    // ── Position edit descriptors (Tn/TLn/TRn): lazy resolution ──
    // fortran_format_to_printf encodes T/TL/TR as "\x08" + op + column inside
    // the literal prefix text.  The marker only RECORDS the target column; the
    // actual spacing is deferred until the next character is emitted (a prefix
    // literal, a formatted value, or trailing text).  This matches Fortran
    // (and gfortran/ifort): a positioning descriptor with no following output
    // produces nothing — FORMAT(I1,T80) prints "1", not "1"+79 blanks.
    //
    // Resolution rules (F90 10.6.1.3 / gfortran observed):
    //   * target > current column → emit (target - current) blanks
    //   * target < current column → overwrite: rewind within the batched
    //     memstream so subsequent output replaces already-emitted chars
    //     (gfortran: FORMAT(I5,T1,I5) prints "12345", the second I5
    //     overwrites the first)
    void _fmt_resolve_tab(FILE* f) {
        if (_fmt_tab_col < 0 || !f) return;
        int target = _fmt_tab_col;
        _fmt_tab_col = -1;
        long cur = ftell(f) - _fmt_line_base;   // current column, 0-based
        if (target > cur) {
            for (long i = cur; i < target; i++) fputc(' ', f);
        } else if (target < cur && _batched) {
            // Overwrite: seek back inside the statement buffer.  Keep track of
            // the high-water mark so the record-ending newline (and flush)
            // still lands at the record end.
            if (ftell(f) > _ms_high_water) _ms_high_water = ftell(f);
            fseek(f, _fmt_line_base + target, SEEK_SET);
        }
        // target == cur: no-op
    }

    // Emit a record-ending newline.  After a backward Tn/TLn overwrite the
    // memstream write position sits inside the record; the newline must be
    // written at the record end (the high-water mark), otherwise it would
    // corrupt the already-emitted characters.
    //
    // A FORMATTED DIRECT record is FIXED length instead (F2018 12.6.2.2), so
    // there a '/' does not emit a newline at all: it pads the current record
    // out to RECL and continues at the next record of the file.  Measured on
    // gfortran 15.2 — `write(u,rec=1,fmt='(f6.4,/,f6.4)') a, b` with RECL=12
    // produces "1.1111      " followed by "2.2222      ", i.e. records 1
    // and 2, where this runtime used to write "1.1111\n2.2222" — a 13-byte
    // stream that no record boundary could be recovered from.  The reference
    // test's own reads then found record 2 holding the single byte "2".
    void _fmt_end_record(FILE* f) {
        if (!f) return;
        if (_batched && _ms_high_water > 0 && ftell(f) < _ms_high_water)
            fseek(f, _ms_high_water, SEEK_SET);
        if (rec_num != 0) {
            long _recl = 0;
            try { _recl = (long)units().get_info(unit_num).recl; } catch (...) {}
            if (_recl > 0) {
                long _rec_start = (long)(rec_num - 1) * _recl;
                long _pos = ftell(f);
                if (_pos >= 0 && _pos < _rec_start + _recl) {
                    static const char _spaces[128] =
                        "                                                               "
                        "                                                               ";
                    long _need = _rec_start + _recl - _pos;
                    while (_need > 0) {
                        long _w = _need > (long)sizeof(_spaces)
                                      ? (long)sizeof(_spaces) : _need;
                        fwrite(_spaces, 1, (size_t)_w, f);
                        _need -= _w;
                    }
                }
                rec_num++;                       // control moves to the next record
                fseeko(f, (off_t)(rec_num - 1) * _recl, SEEK_SET);
                _fmt_line_base = 0;
                _fmt_tab_col = -1;
                return;
            }
        }
        fprintf(f, "\n");
        _fmt_line_base = ftell(f);
        _fmt_tab_col = -1;
    }

    // ── Emit a literal prefix/trailing run, resolving T/TL/TR markers ──
    // Ordinary characters are written verbatim; "\x08" markers set the
    // pending tab column.  A newline ends the record: the column restarts at
    // 0 and any pending tab is cancelled (no trailing blanks).
    void _emit_fmt_text(FILE* f, const char* text) {
        if (!f || !text) return;
        for (const char* s = text; *s; ) {
            if (static_cast<unsigned char>(*s) == 0x08) {
                s++;
                char op = *s++;
                int col = 0;
                while (*s >= '0' && *s <= '9') { col = col * 10 + (*s - '0'); s++; }
                // The marker's digits end at an explicit terminator, never at
                // the first non-digit: a FORMAT literal may start with a
                // digit and must not extend the column.  See _FMT_MARK_END.
                if (static_cast<unsigned char>(*s) == 0x09) s++;
                if (op == 'T') {
                    _fmt_tab_col = col - 1;               // absolute column (1-based → 0-based)
                } else if (op == 'L') {
                    long cur = ftell(f) - _fmt_line_base;
                    _fmt_tab_col = (int)(cur - col);      // left by col
                    if (_fmt_tab_col < 0) _fmt_tab_col = 0;
                } else { // 'R'
                    long cur = ftell(f) - _fmt_line_base;
                    _fmt_tab_col = (int)(cur + col);      // right by col
                }
                continue;
            }
            if (*s == '\n') {
                _fmt_end_record(f);
                s++;
                continue;
            }
            _fmt_resolve_tab(f);   // pending tab applies before this char
            fputc(*s, f);
            s++;
        }
    }

    // ── Write a Fortran Iw integer with overflow detection ──
    // ifort behavior: Iw formats right-justify digits (with leading '-' if negative)
    // in a field of width w. No leading blank is added for positive values.
    // If digit count (including sign) > w, output w asterisks.
    template<typename T>
    static void _write_fortran_int(FILE* fp, const char* fmt_spec, const T& val) {
        // Extract width and precision from printf-style format spec (e.g. %9.2d)
        int w = 0, d = -1;
        bool plus = false;
        if (fmt_spec && fmt_spec[0] == '%') {
            const char* p = fmt_spec + 1;
            // The '+' flag carries the SP sign-control descriptor, which the
            // format parser has already resolved into this spec.  It MUST be
            // re-emitted here: this function rebuilds the format from scratch
            // (to swap in %lld for type safety), so dropping the flag would
            // silently undo '(SP,I5)' — measured: the parser produced the
            // correct '%+5d' and the value still printed ' 42' (round-25
            // audit, F3).
            if (*p == '+') { plus = true; p++; }
            while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
            if (*p == '.') { p++; d = 0; while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); p++; } }
        }
        // Build type-safe format using %lld to avoid UB from %d with int64_t
        std::string _fmt_buf = "%";
        if (plus) _fmt_buf += "+";
        if (w > 0) _fmt_buf += std::to_string(w);
        if (d >= 0) _fmt_buf += "." + std::to_string(d);
        _fmt_buf += "lld";
        char _buf[128];
        std::snprintf(_buf, sizeof(_buf), _fmt_buf.c_str(), (long long)val);
        int _n = (int)std::strlen(_buf);
        if (w > 0 && _n > w) {
            for (int _i = 0; _i < w; _i++) fputc('*', fp);
        } else {
            fputs(_buf, fp);
        }
    }

    // ── Write a single formatted value by index ──
    template<typename T>
    void write_one_fmt(const T& val) {
        if (!fp || !fmt) return;
        // Array types: iterate elements, each uses one format spec
        if constexpr (std::is_array_v<std::decay_t<T>>) {
            for (auto& _elem : val) {
                write_one_fmt(_elem);
            }
            return;
        }
        if constexpr (is_common_arr<std::decay_t<T>>::value) {
            for (int _i = 0; _i < val.capacity(); _i++) {
                write_one_fmt(val.data()[_i]);
            }
            return;
        }
        // Parse format once (memoized by format text — see fmt_parse_cache_*)
        if (!fmt_parsed) {
            fmt_parsed = true;
            if ((_cached_fmt = fmt_parse_cache_find(0, fmt)) != nullptr) {
                // Cache hit: reference the immutable parsed vectors via
                // _cached_fmt (specs/spec_prefixes read-only downstream) and
                // copy only the scalar fields + the strings the builder may
                // mutate (trailing/_outer_prefix/iter_trailing).  This avoids
                // the per-statement vector<string> deep copy.
                pf_full = _cached_fmt->pf_full;
                trailing = _cached_fmt->trailing;
                _outer_prefix = _cached_fmt->_outer_prefix;
                iter_trailing = _cached_fmt->iter_trailing;
                nspec = _cached_fmt->nspec;
                group_break_spec = _cached_fmt->group_break_spec;
                group_size = _cached_fmt->group_size;
                group_start_spec = _cached_fmt->group_start_spec;
                colon_spec = _cached_fmt->colon_spec;
                colon_trailing_len = _cached_fmt->colon_trailing_len;
                data_spec_start = _cached_fmt->data_spec_start;
                has_repeat_group = _cached_fmt->has_repeat_group;
                has_unlimited_group = _cached_fmt->has_unlimited_group;
                spec_prefix_colons = _cached_fmt->spec_prefix_colons;
                trailing_colon = _cached_fmt->trailing_colon;
            } else {
            pf_full = fortran_format_to_printf(fmt, &has_unlimited_group);
            while (!pf_full.empty() && (pf_full.back() == '\n' || pf_full.back() == '\r'))
                pf_full.pop_back();
            // Extract format specifiers (both printf %-specs and custom markers)
            has_repeat_group = false;
            std::string current_prefix;
            // Where a colon sits in the run `current_prefix` is building (-1:
            // none), carried into `spec_prefix_colons` with the run itself so
            // EVERY iteration of a repeated group keeps its own colon.
            int current_prefix_colon = -1;
            const char* s = pf_full.c_str();
            // First collect any prefix before first % or special markers
            while (*s && *s != '%' && static_cast<unsigned char>(*s) != 0x01 && *s != '\x02' && *s != '\x03' && *s != '\x04' && *s != '\x05' && *s != '\x06' && *s != '\x07') current_prefix += *s++;
            while (*s) {
                if (*s == '%') {
                    if (*(s + 1) == '%') {
                        // Escaped literal '%' (printf %%): text, not a spec.
                        // Decode to one literal '%' in the prefix.
                        current_prefix += '%';
                        s += 2;
                    } else {
                        const char* start = s++;
                        while (*s && !isalpha((unsigned char)*s)) s++;
                        if (*s) s++;
                        spec_prefixes.push_back(current_prefix);
                        spec_prefix_colons.push_back(current_prefix_colon);
                        specs.push_back(std::string(start, s - start));
                        current_prefix.clear();
                        current_prefix_colon = -1;
                        nspec++;
                    }
            } else if (static_cast<unsigned char>(*s) == 0x01) {
                    s++; // skip \x01 marker
                    char spec_type = *s++; // E, D, or G
                    // Read width.digits[,scale[,expdigits]] (the trailing
                    // fields are optional: scale for E/D/F, exponent digit
                    // count only when the descriptor spelled Ee)
                    const char* start = s;
                    while (*s && (*s == '.' || (*s >= '0' && *s <= '9'))) s++;
                    // A trailing field is taken only when a field actually
                    // FOLLOWS the comma.  The format's own text may hold a
                    // comma right there — ``1H,`` is how a list writes a
                    // separator (gap_neg_zero_d_format's
                    // ``(1H,,D15.8,')')``) — and consuming it as an empty
                    // optional field dropped the separator from the record.
                    while (*s == ',' && (s[1] == '-' || (s[1] >= '0' && s[1] <= '9'))) {
                        // Include the optional field in the spec
                        s++;
                        if (*s == '-') s++; // negative scale
                        while (*s && *s >= '0' && *s <= '9') s++;
                    }
                    spec_prefixes.push_back(current_prefix);
                    spec_prefix_colons.push_back(current_prefix_colon);
                    specs.push_back(std::string("\x01") + spec_type + std::string(start, s - start));
                    current_prefix.clear();
                    current_prefix_colon = -1;
                    nspec++;
                } else if (*s == '\x02') {
                    // Group start marker: top-level group with repeat>1.
                    // This always becomes the reversion point.
                    s++;
                    has_repeat_group = true;
                    group_break_spec = nspec;
                    group_size = 0;
                    group_start_spec = nspec;
                    // Save the outer prefix (text before the group) so we can
                    // strip it from spec_prefixes[group_break_spec] on reversion.
                    // The outer prefix must only appear on the first record, not
                    // on wrapped records.
                    _outer_prefix = current_prefix;
                    while (*s && *s != '%' && static_cast<unsigned char>(*s) != 0x01 && *s != '\x02' && *s != '\x03' && *s != '\x04' && *s != '\x05' && *s != '\x06' && *s != '\x07') current_prefix += *s++;
                } else if (*s == '\x03') {
                    // Group start marker: top-level group with repeat=1.
                    // The LAST top-level group is always the reversion point,
                    // regardless of repeat count.
                    s++;
                    group_break_spec = nspec;
                    group_start_spec = nspec;
                    group_size = 0;
                    _outer_prefix = current_prefix;
                    while (*s && *s != '%' && static_cast<unsigned char>(*s) != 0x01 && *s != '\x02' && *s != '\x03' && *s != '\x04' && *s != '\x05' && *s != '\x06') current_prefix += *s++;
                } else if (*s == '\x06') {
                    // Group start marker: nested group with repeat=1.
                    // Never serves as a reversion point.
                    s++;
                    group_start_spec = nspec;
                    group_size = 0;
                    while (*s && *s != '%' && static_cast<unsigned char>(*s) != 0x01 && *s != '\x02' && *s != '\x03' && *s != '\x04' && *s != '\x05' && *s != '\x06' && *s != '\x07') current_prefix += *s++;
                } else if (*s == '\x07') {
                    // Group start marker: nested group with repeat>1.
                    // Not used as format reversion point (would skip outer items).
                    s++;
                    group_start_spec = nspec;
                    group_size = 0;
                    while (*s && *s != '%' && static_cast<unsigned char>(*s) != 0x01 && *s != '\x02' && *s != '\x03' && *s != '\x04' && *s != '\x05' && *s != '\x06' && *s != '\x07') current_prefix += *s++;
                } else if (*s == '\x04') {
                    // Between-iteration boundary marker: save iteration trailing
                    // for group completion output on wrapped records.
                    s++;
                    if (group_start_spec >= 0 && iter_trailing.empty()) {
                        iter_trailing = current_prefix;
                        group_size = nspec - group_start_spec;
                    }
                    while (*s && *s != '%' && static_cast<unsigned char>(*s) != 0x01 && *s != '\x02' && *s != '\x03' && *s != '\x04' && *s != '\x05' && *s != '\x06' && *s != '\x07') current_prefix += *s++;
                } else if (*s == '\x05') {
                    // Colon marker: record the spec index where colon appears
                    // (the colon is just before spec `nspec`) and how much of
                    // the trailing run precedes it.  `current_prefix_colon`
                    // carries the position into the run this marker starts,
                    // so a repeated group's colon is recorded for EVERY
                    // iteration, not only the first (see ParsedFmt).
                    s++;
                    if (colon_spec < 0) {
                        colon_spec = nspec;
                        colon_trailing_len = (int)current_prefix.size();
                    }
                    if (current_prefix_colon < 0)
                        current_prefix_colon = (int)current_prefix.size();
                    while (*s && *s != '%' && static_cast<unsigned char>(*s) != 0x01 && *s != '\x02' && *s != '\x03' && *s != '\x04' && *s != '\x05' && *s != '\x06' && *s != '\x07') current_prefix += *s++;
                } else {
                    current_prefix += *s;
                    s++;
                }
            }
            trailing = current_prefix;
            trailing_colon = current_prefix_colon;
            // Determine first data spec for wrap-around using group boundaries.
            // group_break_spec tracks the LAST group with repeat>1.
            // data_spec_start = group start spec index for reversion.
            //
            // A group that contains NO data descriptor (`(i7,(' abcd'))` —
            // the last group is literal text) records the index where its
            // FIRST spec WOULD be, which is `nspec`: reverting there consumes
            // no descriptor at all, so the wrap-around arm recursed forever
            // (measured: stack overflow in fmt_exhaust).  Fortran's format
            // reversion (§12.11.5) restarts at the beginning of the format
            // when no data descriptor remains, so that is the fallback.
            if (group_break_spec >= 0 && group_break_spec < nspec) {
                data_spec_start = group_break_spec;
            } else if (group_break_spec >= 0) {
                // Reversion would land past the last descriptor: the format
                // has no data edit descriptor to restart at while items
                // remain, which F2018 12.11.5 makes an ERROR (gfortran
                // reports it and takes ERR=; measured on fmt_exhaust).
                data_spec_start = -1;
            } else {
                data_spec_start = 0;
            }
            fmt_parse_cache_store(0, fmt, ParsedFmt{
                pf_full, specs, spec_prefixes, trailing, _outer_prefix,
                iter_trailing, nspec, group_break_spec, group_size,
                group_start_spec, colon_spec, data_spec_start, has_repeat_group,
                colon_trailing_len, has_unlimited_group,
                spec_prefix_colons, trailing_colon});
            }
        }

        // Wrapper types: unwrap before any prefix/spec dispatch to avoid
        // duplicating prefix output on the recursive call.
        if constexpr (is_data_var<std::decay_t<T>>::value) {
            write_one_fmt(static_cast<const typename std::decay_t<T>::value_type&>(val));
            return;
        }
        else if constexpr (is_common_ref<std::decay_t<T>>::value) {
            write_one_fmt(static_cast<const typename std::decay_t<T>::value_type&>(val));
            return;
        }

        if (item_index < nspec) {
            // Colon check: if we're about to consume the spec AFTER the colon,
            // items have passed the colon point — mark colon_satisfied.
            if (colon_spec >= 0 && item_index == colon_spec)
                colon_satisfied = true;
            const auto& _pref = _prefixes();
            const auto& _spc = _specs();
            if (!skip_prefix) {
                if (item_index == 0 && !_pref[0].empty())
                    _emit_fmt_text(fp, _pref[0].c_str());
                else if (item_index > 0 && !_pref[item_index].empty())
                    _emit_fmt_text(fp, _pref[item_index].c_str());
            } else {
                skip_prefix = false;
            }
            _fmt_resolve_tab(fp);   // a Tn in the prefix positions THIS value
            const auto& fmt_spec = _spc[item_index];

            // A COMPLEX item is TWO real values under a numeric edit
            // descriptor — the real part by the first descriptor, the
            // imaginary by the next (F2018 13.7.5.2.3 with 12.6.4) — so it
            // must be split BEFORE the descriptor is dispatched: the marker
            // formatter has no real arm for a complex item and answers a
            // blank field, which is why `write(74,'(1P,E13.5)') a` produced
            // 13 spaces and never reached the per-component recursion below
            // (gap_dg_complex_write).  With one descriptor per record the
            // second part opens the NEXT record through normal format
            // reversion (F2018 13.4.3).  This is the ONE split site: it sits
            // after this item's prefix is emitted and before every descriptor
            // dispatch the `if (item_index < nspec)` body performs.
            if constexpr (std::is_same_v<std::decay_t<T>, f2c_c8> ||
                          std::is_same_v<std::decay_t<T>, f2c_c16> ||
                          std::is_same_v<std::decay_t<T>, f2c_c32>) {
                write_one_fmt(val.r);
                write_one_fmt(val.i);
                return;
            }

            // \x01! marks an E/D/G descriptor with an explicit zero digit
            // count under a scale factor other than 1 — a bad format that
            // gfortran files as an ERROR CONDITION of the statement (IOSTAT
            // 5006) and transfers nothing for (gap_dg_fmt_zero_digits).  The
            // item is consumed so the rest of the list stays aligned.
            if (fmt_spec == "\x01!") {
                write_error = true;
                if (iostat_ptr.is_bound()) iostat_ptr.assign(5006);
                iomsg_ptr.assign(
                    "Scale factor out of range in format specifier 'E' or 'D'");
                item_index++;
                return;
            }
            // Custom Fortran G / Z / E / D / ES / EN / kP-scaled F format
            // markers: dispatch to the shared marker formatter (single source
            // of truth shared with the internal-WRITE sprintf_builder path).
            if (fmt_spec.size() >= 2 && static_cast<unsigned char>(fmt_spec[0]) == 0x01 &&
                (fmt_spec[1] == 'G' || fmt_spec[1] == 'Z' || fmt_spec[1] == 'O' ||
                 fmt_spec[1] == 'B' || fmt_spec[1] == 'E' ||
                 fmt_spec[1] == 'D' || fmt_spec[1] == 'S' || fmt_spec[1] == 'N' ||
                 fmt_spec[1] == 'F')) {
                std::string s = fortran_marker_to_string(fmt_spec, val);
                fprintf(fp, "%s", s.c_str());
                item_index++;
                return;
            }
            // Logical format (%c): convert to 'T'/'F'
            // Check for %c, %1c, %8c etc (width between % and c)
            if (fmt_spec.size() >= 2 && fmt_spec.front() == '%' && fmt_spec.back() == 'c') {
                if constexpr (std::is_same_v<T, f2c_l4>)
                    fprintf(fp, fmt_spec.c_str(), val.val ? 'T' : 'F');
                else if constexpr (std::is_same_v<T, f2c_l8>)
                    fprintf(fp, fmt_spec.c_str(), val.val ? 'T' : 'F');
                else if constexpr (std::is_integral_v<T> || std::is_same_v<T, bool>)
                    fprintf(fp, fmt_spec.c_str(), val ? 'T' : 'F');
                else
                    fprintf(fp, fmt_spec.c_str(), val);
            }
            // Type-aware fprintf with Fortran-style overflow check
            else if constexpr (std::is_same_v<std::decay_t<T>, f2c_i4> ||
                               std::is_same_v<std::decay_t<T>, f2c_i4> ||
                               std::is_same_v<std::decay_t<T>, f2c_i8>) {
                // Check for %s format (Hollerith byte output with A format)
                bool _is_char_fmt = fmt_spec.size() >= 2 && 
                    fmt_spec.front() == '%' && fmt_spec.back() == 's';
                if (_is_char_fmt) {
                    // Parse A-format width from fmt_spec (e.g., "%4s" → 4)
                    int _aw = 0;
                    for (size_t _i = 1; _i + 1 < fmt_spec.size(); _i++) {
                        if (fmt_spec[_i] >= '0' && fmt_spec[_i] <= '9')
                            _aw = _aw * 10 + (fmt_spec[_i] - '0');
                    }
                    if (_aw <= 0) _aw = (int)sizeof(std::decay_t<T>);
                    // Fortran A format: write first _aw bytes of internal representation
                    char _hbuf[64]; int _hblen = std::min(_aw, (int)sizeof(std::decay_t<T>));
                    std::memcpy(_hbuf, &val, _hblen);
                    fwrite(_hbuf, 1, _hblen, fp);
                    // Pad with spaces if format width exceeds storage size
                    for (int _i = _hblen; _i < _aw; _i++) fputc(' ', fp);
                } else {
                    _write_fortran_int(fp, fmt_spec.c_str(), val);
                }
            }
            else if constexpr (std::is_same_v<std::decay_t<T>, f2c_r4> ||
                               std::is_same_v<std::decay_t<T>, f2c_r8> ||
                               std::is_same_v<std::decay_t<T>, f2c_r4>) {
                // Check for %s format (Hollerith byte output with A format)
                // REAL variables can contain character data via Hollerith
                bool _is_char_fmt = fmt_spec.size() >= 2 &&
                    fmt_spec.front() == '%' && fmt_spec.back() == 's';
                if (_is_char_fmt) {
                    // Parse A-format width from fmt_spec (e.g., "%4s" → 4)
                    int _aw = 0;
                    for (size_t _i = 1; _i + 1 < fmt_spec.size(); _i++) {
                        if (fmt_spec[_i] >= '0' && fmt_spec[_i] <= '9')
                            _aw = _aw * 10 + (fmt_spec[_i] - '0');
                    }
                    if (_aw <= 0) _aw = (int)sizeof(std::decay_t<T>);
                    // Fortran A format: write first _aw bytes of internal representation
                    char _hbuf[64]; int _hblen = std::min(_aw, (int)sizeof(std::decay_t<T>));
                    std::memcpy(_hbuf, &val, _hblen);
                    fwrite(_hbuf, 1, _hblen, fp);
                    // Pad with spaces if format width exceeds storage size
                    for (int _i = _hblen; _i < _aw; _i++) fputc(' ', fp);
                } else {
                    _write_fortran_real(fp, fmt_spec.c_str(), (double)val);
                }
            }
            else if constexpr (std::is_same_v<std::decay_t<T>, char>) {
                // Single char: format with %c, not %s (ptr)
                // Check for %s, %1s, %8s etc — any %[width]s format
                if (fmt_spec.size() >= 2 && fmt_spec.front() == '%' && fmt_spec.back() == 's')
                    fprintf(fp, "%c", val);
                else
                    fprintf(fp, fmt_spec.c_str(), val);
            }
            else if constexpr (is_fstring<std::decay_t<T>>::value ||
                               is_fstring_dyn<std::decay_t<T>>::value) {
                // Fortran CHARACTER: respect format width for A format
                // Extract width from fmt_spec (e.g., "%2s" → width=2)
                int _spec_w = 0;
                if (fmt_spec.size() >= 3 && fmt_spec.front() == '%' && fmt_spec.back() == 's') {
                    _spec_w = std::atoi(fmt_spec.c_str() + 1);
                }
                {
                    size_t _len = val.capacity();
                    if (_spec_w > 0) {
                        // Fortran Aw for CHARACTER (output): right-justified.
                        // If w > len: pad with leading spaces, then write len chars.
                        // If w < len: write the leftmost w characters (F90 10.7.2.2).
                        // If w == len: write all characters.
                        if (_spec_w < (int)_len) {
                            // Take the leftmost _spec_w characters
                            fwrite(val.data(), 1, _spec_w, fp);
                        } else {
                            if (_spec_w > (int)_len) {
                                for (int _i = 0; _i < _spec_w - (int)_len; _i++)
                                    fputc(' ', fp);
                            }
                            fwrite(val.data(), 1, _len, fp);
                        }
                    } else {
                        // Fortran A (no width): output full length including trailing
                        // spaces (Fortran standard: field width = len of variable)
                        fwrite(val.data(), 1, _len, fp);
                    }
                }
            }
            else if constexpr (std::is_same_v<std::decay_t<T>, std::string>) {
                // std::string from caller-side temp (string concat, etc.)
                // Use c_str() for %s format
                if (fmt_spec.size() >= 2 && fmt_spec.front() == '%' && fmt_spec.back() == 's')
                    fprintf(fp, fmt_spec.c_str(), val.c_str());
                else
                    fprintf(fp, fmt_spec.c_str(), val.c_str());
            }
            else if constexpr (std::is_same_v<std::decay_t<T>, const char*> ||
                               std::is_same_v<std::decay_t<T>, char*>) {
                // C string literal under a Fortran A format: the A edit
                // descriptor outputs exactly w characters — the FIRST w
                // characters when the string is longer (left-truncation), or
                // right-justified with leading spaces when it is shorter.
                // printf %w s pads but never truncates, so handle it here.
                if (fmt_spec.size() >= 2 && fmt_spec.front() == '%' && fmt_spec.back() == 's') {
                    int _aw = 0;
                    for (size_t _i = 1; _i + 1 < fmt_spec.size(); _i++) {
                        if (fmt_spec[_i] >= '0' && fmt_spec[_i] <= '9')
                            _aw = _aw * 10 + (fmt_spec[_i] - '0');
                    }
                    if (_aw <= 0) {
                        fwrite(val, 1, strlen(val), fp);
                    } else {
                        size_t _len = strlen(val);
                        if (_len >= (size_t)_aw)
                            fwrite(val, 1, (size_t)_aw, fp);
                        else {
                            for (int _i = 0; _i < _aw - (int)_len; _i++)
                                fputc(' ', fp);
                            fwrite(val, 1, _len, fp);
                        }
                    }
                } else {
                    fprintf(fp, fmt_spec.c_str(), val);
                }
            }
            else
                fprintf(fp, fmt_spec.c_str(), val);
        } else if (nspec > 0) {
            if (data_spec_start < 0) {
                // Format reversion with no data edit descriptor left:
                // F2018 12.11.5 error condition ("format exhausted with
                // items remaining").  Fatal unless ERR=/IOSTAT= catches it.
                write_error = true;
                iostat_ptr.assign(5007);
                return;
            }
            // Wrap around: end current line, start new line with data format
            // Output the trailing literal text before advancing to new record
            if (!trailing.empty() && !trailing_emitted) {
                _emit_fmt_text(fp, trailing.c_str());
                trailing_emitted = true;
            }
            ever_wrapped = true;
            item_index = data_spec_start;
            // F2018 13.4.4: a top-level UNLIMITED group ``*(...)`` repeats
            // for as many items as the data list has and does NOT start a
            // new record — its repetition is part of the current record.
            // Every other reversion ends the record first (13.4.3), which is
            // why this one difference is stated here rather than by
            // choosing a different data_spec_start.
            if (!has_unlimited_group && !_dollar_control)
                _fmt_end_record(fp);
            // Next call will process through normal flow, but we need to
            // output the value immediately. Call recursively with a flag
            // that suppresses prefix output ONLY IF the trailing text
            // already contained meaningful content (not just \n/whitespace).
            // Without trailing text, the prefix MUST be output (e.g.,
            // Hollerith like 8HSEQGP in FORMAT re-used across records).
            // Reset trailing_emitted for the new record.
            trailing_emitted = false;
            skip_prefix = !trailing.empty() && trailing.find_first_not_of(" \t\n\r") != std::string::npos;
            // If reverting to a group start, strip the outer prefix that should
            // only appear on the first record (e.g., '>' in '>',2(i2,i3,'_')).
            const auto& _pref2 = _prefixes();
            if (!skip_prefix && !_outer_prefix.empty() &&
                data_spec_start >= 0 && data_spec_start < nspec &&
                _pref2[data_spec_start].find(_outer_prefix) == 0) {
                std::string intra = _pref2[data_spec_start].substr(_outer_prefix.length());
                if (!intra.empty()) {
                    _emit_fmt_text(fp, intra.c_str());
                }
                skip_prefix = true;
            }
            write_one_fmt(val);
            // After reversion, do NOT output the next spec's prefix or
            // advance item_index here. The recursive write_one_fmt already
            // advanced past the spec it used. The remaining prefix will be
            // handled by the next write_one_fmt if more values follow, or
            // by the destructor if no more values remain.
            // Skip any trailing prefix from the spec just written.
            skip_prefix = false;
            return;
        } else {
            // No format specifiers — print literal text + newline.
            // trailing holds the fully-decoded literal text (escaped %%
            // already collapsed to '%'), while pf_full may still contain
            // printf escapes and group markers.
            _emit_fmt_text(fp, trailing.c_str());
            fprintf(fp, "\n");
            _fmt_line_base = ftell(fp);
            _fmt_tab_col = -1;
        }
        item_index++;
    }

    // ── Write a single list-directed value ──
    template<typename T>
    void write_one_default(const T& val) {
        if (!fp) return;

        // ── Complex types: compute actual formatted width for accurate wrapping ──
        if constexpr (std::is_same_v<std::decay_t<T>, f2c_c8> ||
                      std::is_same_v<std::decay_t<T>, f2c_c16> ||
                      std::is_same_v<std::decay_t<T>, f2c_c32>) {
            std::string rs, is;
            int actual_width;
#ifndef F2C_COMPILER_IFORT
            // gfortran: ONE field holding "(re,im)", the two components
            // right-justified in it (see fortran_list_complex_field).
            int _comp_w;
            if constexpr (std::is_same_v<std::decay_t<T>, f2c_c8>) {
                constexpr int cp = 9;
                rs = (std::isnan((double)val.r) || std::isinf((double)val.r))
                     ? std::string(_list_complex_nonfinite((double)val.r))
                     : fortran_list_real<cp>((double)val.r);
                is = (std::isnan((double)val.i) || std::isinf((double)val.i))
                     ? std::string(_list_complex_nonfinite((double)val.i))
                     : fortran_list_real<cp>((double)val.i);
                _comp_w = 16;
            } else if constexpr (std::is_same_v<std::decay_t<T>, f2c_c16>) {
                rs = (std::isnan((double)val.r) || std::isinf((double)val.r))
                     ? std::string(_list_complex_nonfinite((double)val.r))
                     : fortran_list_real<F2C_SIGD_R8>((double)val.r);
                is = (std::isnan((double)val.i) || std::isinf((double)val.i))
                     ? std::string(_list_complex_nonfinite((double)val.i))
                     : fortran_list_real<F2C_SIGD_R8>((double)val.i);
                _comp_w = 25;
            } else {
                rs = fortran_list_real_ld(val.r);
                is = fortran_list_real_ld(val.i);
                _comp_w = 0;
            }
            std::string _field = (_comp_w > 0)
                ? fortran_list_complex_field(rs, is, _comp_w)
                : (" (" + _list_blanks_trim(rs) + "," + _list_blanks_trim(is) + ")");
            actual_width = 1 + static_cast<int>(_field.size());  // separator + field
            // Wrapping check using actual width.  The whole block is dead for
            // a target compiler that does not wrap (see list_directed_wraps) —
            // there is no width to check a column against.
            if (list_directed_wraps && !first) {
                if (col_pos + actual_width > line_width) {
                    fputc('\n', fp);
                    col_pos = 0;
                }
            }
            fprintf(fp, " %s", _field.c_str());
#else
            if constexpr (std::is_same_v<std::decay_t<T>, f2c_c8>) {
                rs = fortran_list_real_r4((double)val.r);
                is = fortran_list_real_r4((double)val.i);
            } else if constexpr (std::is_same_v<std::decay_t<T>, f2c_c16>) {
                rs = fortran_list_real<F2C_SIGD_R8>((double)val.r);
                is = fortran_list_real<F2C_SIGD_R8>((double)val.i);
            } else {
                rs = fortran_list_real_ld(val.r);
                is = fortran_list_real_ld(val.i);
            }
            // The field each COMPONENT would occupy on its own — the width
            // the real formatter just produced.  A list-directed COMPLEX item
            // occupies ``2 * that + 2`` columns and its packed ``(r,i)`` text
            // is RIGHT-JUSTIFIED in it.  Measured on gfortran (both kinds,
            // positive/negative/E-notation components):
            //
            //   real*4 item = 17 columns  → complex*8 item = 36
            //   real*8 item = 26 columns  → complex*16 item = 54
            //   print *, (1.0,0.0)      → 13 spaces + "(1.00000000,0.00000000)"
            //   print *, (-1.5,-2.5)    → 11 spaces + "(-1.50000000,-2.50000000)"
            //   print *, (1.0d0,2.0d0)  → 15 spaces + "(1.0000000000000000,2.0…)"
            //
            // (The components themselves lose their own padding, so the
            // leading run is the field width minus the packed text.)
            // An IFORT list-directed COMPLEX item is the separator space plus
            // the packed "(r,i)" text — NOT a right-justified field.  ifort's
            // own output for this case (measured, i8_ifort golden of
            // complex_called) is
            //   print *, "Initial complex in main: ", test
            //   -> " Initial complex in main:  (2.00000000000000,3.00000000000000)"
            // i.e. the item's leading run is ONE space, whatever the
            // components' fields are.
            //
            // The right-justified field this branch used to build is
            // GFORTRAN's rule (the comment that described it quoted gfortran
            // measurements), applied inside an ifort branch: with
            // fortran_list_real's 24-column ifort field the arithmetic gave a
            // 16-space lead, so an ifort build emitted 15 extra blanks per
            // complex item.  The item formatter below — which is compiled for
            // ifort — has always written the single space, so the two
            // disagreed; this aligns the width arithmetic with it.
            // Pack the components: the item prints "(r,i)" with no interior
            // padding, so the width arithmetic below must measure the PACKED
            // text (the formatter's fields are padded to a fixed column).
            size_t rs_start = rs.find_first_not_of(' ');
            size_t is_start = is.find_first_not_of(' ');
            if (rs_start != std::string::npos) rs = rs.substr(rs_start);
            if (is_start != std::string::npos) is = is.substr(is_start);
            while (!rs.empty() && rs.back() == ' ') rs.pop_back();
            while (!is.empty() && is.back() == ' ') is.pop_back();
            const int packed = 1 + static_cast<int>(rs.size()) + 1 +
                               static_cast<int>(is.size()) + 1;  // "(rs,is)"
            const int lead = 1;
            actual_width = lead + packed;
            // Wrapping check using actual width.  The whole block is dead for
            // a target compiler that does not wrap (see list_directed_wraps) —
            // there is no width to check a column against.
            if (list_directed_wraps && !first) {
                if (col_pos + actual_width > line_width) {
                    fputc('\n', fp);
                    col_pos = 0;
                }
            }
            fprintf(fp, "%*s(%s,%s)", lead, "", rs.c_str(), is.c_str());
#endif
            col_pos += actual_width;
            prev_char = false;
            first = false;
            return;
        }

        // Line wrapping for Fortran-compatible list-directed output.
        // Estimate field width and wrap at line_width to match Fortran
        // behavior.  Dead for a target compiler that does not wrap (see
        // list_directed_wraps): it has no width, so neither the estimate nor
        // the comparison against one exists for it.
        if (list_directed_wraps && !first) {
            // Unwrap wrapper types (common_ref, data_var) for est calculation.
            // Use partial specialization via a helper to avoid instantiation
            // errors on non-class types.
            using est_type = typename f2c::detail::unwrap_common_ref<std::decay_t<T>>::type;
            int est = 21;  // default: f2c_i4 with -i8
            if constexpr (std::is_same<est_type, f2c_l4>::value) {
                est = 2;
            } else if constexpr (std::is_same<est_type, f2c_l8>::value) {
                est = 2;
            } else if constexpr (std::is_same<est_type, bool>::value) {
                est = 2;  // bare bool (e.g. llt/lge results): " %c" = 2 chars,
                          // same as f2c_l4 — the est estimate must match
                          // write_default_fp's actual output width or the
                          // 80-column (ifort) wrap fires far too early
            } else if constexpr (std::is_same<est_type, f2c_i8>::value) {
#ifdef F2C_COMPILER_IFORT
                est = 22;  // ifort i8: " %21lld" = 22 chars total
#else
                est = 21;  // " %20ld" = 21 chars total
#endif
            } else if constexpr (std::is_same<est_type, f2c_i1>::value) {
                est = 5;  // " %4d" = 5 chars total
            } else if constexpr (std::is_same<est_type, f2c_i2>::value) {
                est = 7;
            } else if constexpr (std::is_same<est_type, char>::value)
                est = 2;
            else if constexpr (std::is_same<est_type, const char*>::value ||
                               std::is_same<est_type, char*>::value)
                est = strlen(val) + 1;  // string content (bytes) + leading space
            else if constexpr (std::is_same<est_type, std::string>::value)
                est = val.size() + 1;  // string content (bytes) + leading space
            else if constexpr (is_fstring<est_type>::value ||
                               is_fstring_dyn<est_type>::value)
                est = val.len();  // full width including trailing spaces
            else if constexpr (std::is_same<est_type, f2c_r4>::value)
#ifdef F2C_COMPILER_IFORT
                est = 15;  // ifort r4: 15-char field
#else
                est = 17;  // gfortran REAL*4: right-justified in 17-char field
#endif
            else if constexpr (std::is_same<est_type, f2c_r8>::value)
                est = 24;
            // Integer fields follow the type's OWN width, which is now static:
            // f2c_i4 is 4-byte and f2c_i8 is 8-byte in every configuration.
            else if constexpr (std::is_same<est_type, f2c_i8>::value) {
#ifdef F2C_COMPILER_IFORT
                est = 22;  // ifort i8: " %21lld" = 22 chars total
#else
                est = 21;  // " %20lld" = 21 chars total
#endif
            }
            else if constexpr (std::is_same<est_type, f2c_i4>::value)
                est = 12;  // "%12d"
            if (col_pos + est > line_width) {
                fputc('\n', fp);
                col_pos = 0;
            }
        }

        constexpr bool is_char = std::is_same_v<std::decay_t<decltype(val)>, char> ||
                                 std::is_same_v<std::decay_t<decltype(val)>, const char*> ||
                                 std::is_same_v<std::decay_t<decltype(val)>, char*> ||
                                 std::is_same_v<std::decay_t<T>, std::string>;
        // Track whether we used nospace for char (for col_pos calculation below)
        bool _wrote_char_nospace = false;
        if constexpr (is_char) {
            if constexpr (std::is_same_v<std::decay_t<decltype(val)>, char>) {
                bool _use_nospace = (!first && prev_char);
                if (_use_nospace) {
                    write_default_nospace_fp(fp, val);
                    _wrote_char_nospace = true;
                } else
                    write_default_fp(fp, val);
                prev_char = true;
            } else {
                // const char* / char* / std::string: hand to the list-directed
                // character writer, which wraps only where the target compiler
                // wraps (ifort splits long character values across records at
                // 80 columns; gfortran emits them as one record).
                bool _leading = !first ? (col_pos == 0 || !prev_char) : true;
                if constexpr (std::is_same_v<std::decay_t<decltype(val)>, std::string>) {
                    write_list_chars_wrapped<list_directed_wraps>(
                        fp, val.data(), val.size(), col_pos, line_width, _leading);
                } else {
                    const char* _cstr = val;
                    write_list_chars_wrapped<list_directed_wraps>(
                        fp, _cstr ? _cstr : "", _cstr ? std::strlen(_cstr) : 0,
                        col_pos, line_width, _leading);
                }
                prev_char = true;
            }
        } else if constexpr (is_fstring<std::decay_t<T>>::value ||
                             is_fstring_dyn<std::decay_t<T>>::value) {
            // fstring<N> / fstring_dyn: check DELIM setting from unit info
            std::string delim;
            if (unit_num > 0) {
                try { delim = units().get_info(unit_num).delim; } catch (...) {}
            }
            bool is_apostrophe = (delim == "APOSTROPHE" || delim == "apostrophe");
            bool is_quote = (delim == "QUOTE" || delim == "quote");
            if (is_apostrophe || is_quote) {
                // Add separator space between items on the same record.
                // Fortran list-directed output: no separator before the first
                // item on a record, no separator between consecutive character
                // items, separator space between non-character and character.
                if (!first && (col_pos == 0 || !prev_char))
                    fprintf(fp, " ");
                // Record-leading space for the first item (Fortran carriage
                // control)
                if (first)
                    fprintf(fp, " ");
                char q = is_apostrophe ? '\'' : '"';
                fputc(q, fp);
                // Write full content including trailing spaces (Fortran
                // includes the full field width when delim is set)
                fwrite(val.data(), 1, val.capacity(), fp);
                fputc(q, fp);
                // Legacy column accounting (content length only)
                col_pos += static_cast<int>(val.capacity());
            } else {
                // Fortran list-directed: output full width including trailing
                // spaces.  The character writer wraps only where the target
                // compiler wraps (ifort splits long character values
                // mid-record; gfortran emits them as one record).
                bool _leading = !first ? (col_pos == 0 || !prev_char) : true;
                write_list_chars_wrapped<list_directed_wraps>(
                    fp, val.data(), val.capacity(), col_pos, line_width, _leading);
            }
            prev_char = true;
        } else if constexpr (is_common_arr<std::decay_t<T>>::value) {
            // common_arr<T,N>: iterate elements through write_one_default
            // (which handles wrapping/col_pos tracking per element).
            for (int _i = 0; _i < val.capacity(); _i++) {
                write_one_default(val.data()[_i]);
            }
            prev_char = false;
        } else if constexpr (std::is_array_v<std::decay_t<T>>) {
            // C-style array: iterate each element through write_one_default
            for (auto& _elem : val) {
                write_one_default(_elem);
            }
            prev_char = false;
        } else if constexpr (std::is_same_v<std::decay_t<T>, f2c_i4>) {
            // List-directed integer: the field follows the type's OWN width,
            // which is static — f2c_i4 is 4-byte in every configuration, so a
            // "%11d" field, and f2c_i8 (handled above) gets the 8-byte field.
            // ifort uses 12-char fields for i4 (1 separator + 11-digit value).
            // SIGN='PLUS' adds the '+' INSIDE that same field.
            fprintf(fp, unit_sign_plus(unit_num) ? " %+11d" : " %11d", (int)val);
            prev_char = false;
        } else {
            write_default_fp(fp, val, unit_sign_plus(unit_num));
            prev_char = false;
        }
        first = false;

        // Update column position after writing
        // Handle wrapper types (common_ref, data_var) by unwrapping
        // and updating col_pos based on the underlying type.
        using col_type = typename detail::unwrap_common_ref<std::decay_t<T>>::type;
        if constexpr (std::is_same<col_type, f2c_i8>::value) {
#ifdef F2C_COMPILER_IFORT
            col_pos += 22;  // " %21lld" = 22 chars total (ifort i8 field)
#else
            col_pos += 21;  // " %20ld" = 21 chars total
#endif
        } else if constexpr (std::is_same<col_type, f2c_i4>::value) {
            col_pos += 12;  // " %11d" = 12 chars total
        } else if constexpr (std::is_same<col_type, f2c_l4>::value ||
                             std::is_same<col_type, f2c_l8>::value ||
                             std::is_same<col_type, bool>::value)
            col_pos += 2;  // bool: " %c" = 2 chars, same as f2c_l4
        else if constexpr (std::is_same<col_type, f2c_i1>::value)
            col_pos += 5;  // " %4d" = 5 chars total
        else if constexpr (std::is_same<col_type, f2c_i2>::value)
            col_pos += 7;
        else if constexpr (std::is_same<col_type, f2c_r4>::value)
#ifdef F2C_COMPILER_IFORT
            col_pos += 15;  // ifort r4: 15-char field
#else
            col_pos += 17;
#endif
        else if constexpr (std::is_same<col_type, f2c_r4>::value)
#ifdef F2C_COMPILER_IFORT
            col_pos += 15;  // ifort i4: 15-char field
#else
            col_pos += 17;  // REAL*4: 17-char field
#endif
        else if constexpr (std::is_same<col_type, f2c_r8>::value)
            col_pos += 24;
        else {
            // Character values (const char*, char*, std::string, fstring<N>,
            // fstring_dyn) updated col_pos inside their output branch:
            // write_list_chars_wrapped tracks exact columns incl. wrapping,
            // and the fstring DELIM branch accounts for content length there.
            // The char (single) case below keeps its legacy accounting.
            if constexpr (std::is_same<std::decay_t<T>, char>::value) {
                // char: write_default_fp prints " %c" (2 chars: space + char)
                // or write_default_nospace_fp prints "%c" (1 char, no leading space)
                col_pos += _wrote_char_nospace ? 1 : 2;
            } else if constexpr (std::is_same<std::decay_t<T>, const char*>::value ||
                                 std::is_same<std::decay_t<T>, char*>::value ||
                                 std::is_same<std::decay_t<T>, std::string>::value ||
                                 is_fstring<std::decay_t<T>>::value ||
                                 is_fstring_dyn<std::decay_t<T>>::value) {
                // col_pos already updated in the output branch
            } else {
                // Bare scalar types.  For integral values the output width
                // is fixed by write_default_fp (compiler-matched), so
                // update col_pos exactly — a stream-offset probe (ftell)
                // would count newlines from mid-statement string wrapping
                // and inflate the record column, splitting the next item
                // early under a narrow line_width (sizeof.f variant).
                if constexpr (std::is_integral_v<std::decay_t<T>>) {
                    if constexpr (sizeof(std::decay_t<T>) >= 8) {
#ifdef F2C_COMPILER_IFORT
                        col_pos += 22;  // " %21lld"
#else
                        col_pos += 21;  // " %20ld"
#endif
                    } else {
                        // Sub-8-byte integrals use F2C_FMT_I4,
                        // whose field is 12 columns wide.
                        col_pos += 12;
                    }
                } else {
                    // Other variable-width types: col_pos = current stream
                    // offset.  With per-statement batching fp is a fresh
                    // memstream whose offset is the statement-relative
                    // position (the previous code added the real stream's
                    // absolute start position, making col_pos grow across
                    // statements so the wrap fired mid-record on the second
                    // WRITE and later — sizeof.f under ifort's 80-column
                    // line_width).  A non-seekable stream (stdout pipe:
                    // ftell == -1) leaves col_pos unchanged, as before.
                    long cur = ftell(fp);
                    if (cur >= 0) col_pos = static_cast<int>(cur);
                }
            }
        }
    }

    // ── Array write (Fortran DIMENSION) ──
    template<typename T, size_t N>
    write_builder& operator,(const T (&arr)[N]) {
        if (!fp || _suppressed || _rejected) return *this;
        if (is_unformatted) {
            _unformatted_begin_record();
            _unf_append_bytes(arr, sizeof(T) * N);
        } else if (fmt) {
            for (size_t _i = 0; _i < N; ++_i) {
                write_one_fmt(arr[_i]);
            }
        } else {
            for (size_t _i = 0; _i < N; ++_i) {
                write_one_default(arr[_i]);
            }
        }
        return *this;
    }

    // ── operator, for std::vector (allocatable arrays) ──
    template<typename T>
    write_builder& operator,(const std::vector<T>& vec) {
        if (!fp || _suppressed || _rejected) return *this;
        if (is_unformatted) {
            _unformatted_begin_record();
            _unf_append_bytes(vec.data(), sizeof(T) * vec.size());
        } else if (fmt) {
            for (size_t _i = 0; _i < vec.size(); ++_i) {
                write_one_fmt(vec[_i]);
            }
        } else {
            for (size_t _i = 0; _i < vec.size(); ++_i) {
                write_one_default(vec[_i]);
            }
        }
        return *this;
    }

    // ── operator, for f2c::arr (unified array type, owns or view) ──
    template<typename T, int N>
    write_builder& operator,(const f2c::arr<T, N>& arr) {
        if (!fp || _suppressed || _rejected) return *this;
        if (is_unformatted) {
            _unformatted_begin_record();
            _unf_append_bytes(arr.data(), sizeof(T) * static_cast<size_t>(arr.capacity()));
        } else if (fmt) {
            for (int _i = 0; _i < arr.capacity(); ++_i) {
                write_one_fmt(arr.flat_elem(_i));
            }
        } else {
            for (int _i = 0; _i < arr.capacity(); ++_i) {
                write_one_default(arr.flat_elem(_i));
            }
            prev_char = is_fstring<T>::value;
        }
        return *this;
    }

    // ── operator, for f2c::fortran_array (module ALLOCATABLE/POINTER
    // descriptor view) ──
    // A module deferred-shape array's linker symbol is a compiler descriptor
    // whose C++ view is f2c::fortran_array<T, N> (fortran_descriptor.h is
    // included before write.h).  Elements are addressed through the
    // descriptor's own 1-based operator() — the ONLY element accessor the
    // view exposes (a native-Fortran descriptor carries lbound/stride, so
    // flat data()/[] indexing would be wrong) — iterating its runtime
    // size().  This mirrors the f2c::arr/ptr_array whole-array writes above.
    template<typename T, int N>
    write_builder& operator,(const f2c::fortran_array<T, N>& farr) {
        if (!fp || _suppressed || _rejected) return *this;
        ptrdiff_t _n = farr.size();
        if (is_unformatted) {
            _unformatted_begin_record();
            if constexpr (f2c::fortran_array<T, N>::_is_char_marker) {
                // A PACKED deferred-length CHARACTER array's element is a
                // (address, length) VIEW, so there is no element OBJECT to
                // take the address of: an unformatted write transfers each
                // element's characters, at the width the descriptor records.
                const size_t _w = static_cast<size_t>(farr.elem_len_bytes());
                const char* _b = reinterpret_cast<const char*>(farr.base());
                for (ptrdiff_t _i = 0; _i < _n; ++_i)
                    _unf_append_bytes(_b + static_cast<size_t>(_i) * _w, _w);
            } else {
                for (ptrdiff_t _i = 1; _i <= _n; ++_i) {
                    _unf_append_bytes(&farr(_i), sizeof(T));
                }
            }
        } else if (fmt) {
            for (ptrdiff_t _i = 1; _i <= _n; ++_i) {
                write_one_fmt(farr(_i));
            }
        } else {
            for (ptrdiff_t _i = 1; _i <= _n; ++_i) {
                write_one_default(farr(_i));
            }
            prev_char = is_fstring<T>::value;
        }
        return *this;
    }

    // ── operator, for f2c::ptr_array (F90 POINTER arrays) ──
    template<typename T, int Rank>
    write_builder& operator,(const f2c::ptr_array<T, Rank>& parr) {
        if (!fp || _suppressed || _rejected) return *this;
        if (is_unformatted) {
            _unformatted_begin_record();
            // A stepped association is not a contiguous run, so its elements
            // are appended one at a time — the same walk the formatted
            // branches below take.  A contiguous association keeps the bulk
            // record it has always written.
            if (parr.contiguous()) {
                _unf_append_bytes(parr.data(), sizeof(T) * parr.size());
            } else {
                for (size_t _i = 0; _i < parr.size(); ++_i) {
                    _unf_append_bytes(&parr.flat_elem(_i), sizeof(T));
                }
            }
        } else if (fmt) {
            for (size_t _i = 0; _i < parr.size(); ++_i) {
                write_one_fmt(parr.flat_elem(_i));
            }
        } else {
            for (size_t _i = 0; _i < parr.size(); ++_i) {
                write_one_default(parr.flat_elem(_i));
            }
        }
        return *this;
    }

    // ── operator, for f2c::scalar_ptr (F90 scalar POINTER) ──
    // Auto-dereference to the underlying value for write.
    template<typename T>
    write_builder& operator,(const f2c::scalar_ptr<T>& ptr) {
        if (!fp || _suppressed || _rejected) return *this;
        const T& val = *static_cast<const T*>(ptr.data());
        if (is_unformatted) {
            _unformatted_begin_record();
            _unf_append_bytes(&val, sizeof(T));
        } else if (fmt) {
            write_one_fmt(val);
        } else {
            write_one_default(val);
        }
        return *this;
    }

    // ── operator, for implied-DO with external var ref ──
    template<typename T>
    write_builder& operator,(const implied_do_ref<T>& ido) {
        if (!fp || _suppressed || _rejected) return *this;
        if (is_unformatted) {
            _unformatted_begin_record();
            ido.for_each([this](const T& val) { _unf_append_bytes(&val, sizeof(T)); });
        } else if (fmt) {
            ido.for_each([this](const T& val) { write_one_fmt(val); });
        } else {
            ido.for_each([this](const T& val) { this->write_one_default(val); });
            // prev_char is preserved from the last write_one_default call
            first = false;
        }
        return *this;
    }

    // ── operator, for a GROUP of part references over one array ──
    // An array of a derived type contributes EACH ELEMENT's components, in
    // element order (F2018 12.6.4.8).  Emitting one ``part_ref`` per
    // component walked the array once per component instead, which is
    // component-major (measured: gap_dg_array_memcpy_5's ``print *, a`` gave
    // ``0 0 uvwxyz`` where gfortran gives ``0 uvw 0 xyz``).  The group walks
    // the base once and hands every component of an element over before
    // advancing — see ``part_ref_rows`` in part_ref.h.
    template<typename Base, typename... Accs>
    write_builder& operator,(const f2c::part_ref_rows<Base, Accs...>& rows) {
        if (!fp || _suppressed || _rejected) return *this;
        if (is_unformatted) {
            _unformatted_begin_record();
            rows.for_each([this](const auto& val) {
                _unf_append_bytes(&val, sizeof(std::decay_t<decltype(val)>));
            });
        } else if (fmt) {
            rows.for_each([this](const auto& val) { write_one_fmt(val); });
        } else {
            rows.for_each([this](const auto& val) {
                this->write_one_default(val);
            });
            first = false;
        }
        return *this;
    }

    // ── operator, for implied-DO (formatted mode) ──
    template<typename F, typename R>
    write_builder& operator,(const implied_do<F, R>& ido) {
        if (!fp || _suppressed || _rejected) return *this;
        if (is_unformatted) {
            _unformatted_begin_record();
            ido.for_each([this](const auto& val) {
                _unf_append_bytes(&val, sizeof(std::decay_t<decltype(val)>));
            });
        } else if (fmt) {
            ido.for_each([this](const auto& val) {
                write_one_fmt(val);
            });
        } else {
            // List-directed
            ido.for_each([this](const auto& val) {
                this->write_one_default(val);
            });
            // prev_char is preserved from the last write_one_default call
            first = false;
        }
        return *this;
    }

    // ── Direct-access seek ──
    // Position at the start of the statement's RECORD, ONCE.  Every data item
    // of a direct WRITE belongs to that one record (F2018 12.6.2.2), so a
    // second seek would move the stream back over what the earlier items just
    // wrote.  The formatted arms already carried a `direct_seek_done` guard of
    // their own; the unformatted arm did not, and re-seeking per item left
    // only the LAST item's bytes in the record (measured: gap_dg_direct_io_10
    // — `write(48,rec=3) bda1(1:10:2), bda1(4:3), bda1(2:10:2)` kept the last
    // section alone, and the READ that followed found the wrong elements).
    // Owning the guard HERE means no caller can forget it.
    void _seek_to_record() {
        if (rec_num != 0 && !direct_seek_done) {
            auto& info = units().get_info(unit_num);
            if (info.recl > 0 && fp) {
                fseeko(fp, (off_t)(rec_num - 1) * info.recl, SEEK_SET);
            }
            direct_seek_done = true;
        }
    }

    // ── operator, for data_var<T> (unwraps to plain T) ──
    template<typename T>
    write_builder& operator,(const f2c::data_var<T>& val) {
        // Unwrap so write_one_default sees the plain type T and applies
        // correct formatting instead of falling into the generic branch.
        return (*this), static_cast<const T&>(val.val);
    }

    // ── operator, for regular values ──
    // Take by value to force materialization of type-punned COMMON
    // block accesses at call sites.  Without this, -O3 may elide
    // subsequent writes (gap_xcsa_2 cross-file type mismatch).
    template<typename T>
    write_builder& operator,(T val) {
        if (!fp || write_error || _suppressed || _rejected) return *this;
        if (is_unformatted) {
            _unformatted_begin_record();
            if constexpr (std::is_array_v<std::decay_t<T>>) {
                for (auto& _elem : val) {
                    _unf_append_bytes(&_elem, sizeof(_elem));
                }
            } else if constexpr (is_common_arr<std::decay_t<T>>::value) {
                for (int _i = 0; _i < val.capacity(); _i++) {
                    _unf_append_bytes(val.data() + _i, sizeof(val.data()[0]));
                }
            } else if constexpr (is_fstring<std::decay_t<T>>::value ||
                                 is_fstring_dyn<std::decay_t<T>>::value) {
                // CHARACTER (any declared length): the unformatted record
                // carries LEN bytes of the string buffer (trailing spaces
                // included) — never the C++ object itself.  sizeof(fstring<N>)
                // happens to equal N, but fstring_view / fstring_dyn /
                // fortran_char do not (gap_unf_write_charstar_arg).
                _unf_append_bytes(val.data(), val.capacity());
            } else if constexpr (std::is_same_v<std::decay_t<T>, std::string>) {
                // A CHARACTER EXPRESSION's value is a std::string (a
                // concatenation, TRIM, NEW_LINE, ...).  Unformatted I/O
                // transfers the character count, never the object's bytes:
                // sizeof(std::string) is 32, so the fallback below wrote the
                // object representation into the record (measured: a 15-
                // character concatenation produced a 32-byte record of heap
                // pointers, and the READ that followed found no data).
                _unf_append_bytes(val.data(), val.size());
            } else if constexpr (has_size_and_bracket<T>::value) {
                for (int _i = 0; _i < static_cast<int>(val.size()); ++_i) {
                    auto _elem = val.flat_elem(_i);
                    _unf_append_bytes(&_elem, sizeof(_elem));
                }
            } else if constexpr (is_common_ref<std::decay_t<T>>::value) {
                using _VT = typename std::decay_t<T>::value_type;
                _VT _v = static_cast<_VT>(val);
                _unf_append_bytes(&_v, sizeof(_VT));
            } else {
                _unf_append_bytes(&val, sizeof(T));
            }
        } else if (fmt) {
            if (rec_num != 0 && !direct_seek_done) { _seek_to_record(); direct_seek_done = true; }
            if constexpr (std::is_array_v<std::decay_t<T>>) {
                for (auto& _elem : val) {
                    write_one_fmt(_elem);
                }
            } else if constexpr (is_common_arr<std::decay_t<T>>::value) {
                for (int _i = 0; _i < val.capacity(); _i++) {
                    write_one_fmt(val.data()[_i]);
                }
            } else if constexpr (has_size_and_bracket<T>::value) {
                for (int _i = 0; _i < static_cast<int>(ws_elem_count(val)); ++_i) {
                    write_one_fmt(val.flat_elem(_i));
                }
            } else {
                write_one_fmt(val);
            }
        } else {
            if constexpr (has_size_and_bracket<T>::value) {
                for (int _i = 0; _i < static_cast<int>(ws_elem_count(val)); ++_i) {
                    write_one_default(val.flat_elem(_i));
                }
            } else {
                write_one_default(val);
            }
        }
        return *this;
    }

    template<size_t N>
    write_builder& operator,(const char (&val)[N]) {
        if (!fp || write_error || _suppressed || _rejected) return *this;
        if (is_unformatted) {
            _unformatted_begin_record();
            _unf_append_bytes(val, N - 1);
        } else if (fmt) {
            if (rec_num != 0 && !direct_seek_done) { _seek_to_record(); direct_seek_done = true; }
            write_one_fmt(val);
        } else {
            write_one_default(val);
        }
        return *this;
    }

    template<typename T, size_t N, size_t M>
    write_builder& operator,(const T (&arr)[N][M]) {
        for (size_t j = 0; j < M; ++j) {
            for (size_t i = 0; i < N; ++i) {
                (*this), arr[i][j];
            }
        }
        return *this;
    }

    // ── Destructor: finalize output ──
    ~write_builder();
};

#if !defined(F2C_RT_EXTERN_DECL)
F2C_RT_INLINE void write_builder::_init_write_builder() {
    f2c_write_depth++;
    if (f2c_write_depth > 1) _suppressed = true;
    // A DEFINED-I/O procedure's transfer to the internal unit: each
    // STATEMENT formats into the frame's private memstream from the
    // start (see runtime/unit_manager.h's internal_io_frame block).
    if (unit_num == internal_unit_number && internal_io_top
            && internal_io_top->fp) {
        rewind(internal_io_top->fp);
    }
    // One fetch of the process-lifetime singleton for the whole
    // preamble (it is constructed once and never replaced).
    UnitManager& U = units();
    // A WRITE is a data transfer at the current position: it ends the
    // "positioned past the end-of-file record" state a failed READ
    // leaves behind, so the next BACKSPACE returns THIS record rather
    // than stepping back onto the (now stale) end-of-file record.
    if (unit_num > 0) U.get_info(unit_num).eof_read_pending = false;
    // Ask about the unit the TRANSFER resolved to.  A negative unit is
    // not a connection of its own under ifort (``get_transfer_fp`` sends
    // it to the preconnected output — see the note there), and the old
    // ``unit_num > 0`` guard skipped the access check for exactly the
    // units that never got one, leaving gap_dg_negative_unit's
    // ``write(unit=-1)`` refused later with 47.
    if (fp && unit_num != internal_unit_number
            && !U.can_write(unit_num)
            && !(unit_num < 0 && U.can_write(6)))
        write_error = true;
    if (_suppressed && active_batched_write && active_batched_write != this)
        active_batched_write->_flush_batched();
    if (!is_unformatted) {
        U.flush_unf_buf(unit_num);
        _maybe_start_batching();
    }
}

F2C_RT_INLINE write_builder::~write_builder() {
    f2c_write_depth--;
    if (_moved_out) { return; }
    // One fetch of the process-lifetime singleton for the whole
    // finalization.  The reference stays valid because the manager is
    // heap-allocated once and deliberately never destroyed, so the
    // body below never needs to re-fetch it (it held ~20 fetches
    // otherwise, every one of them in this single function, which runs
    // once per executed WRITE statement).
    UnitManager& U = units();
    if (_suppressed) {
        // Nested write (depth > 1): output newline for record break
        // but skip all other finalization.  This matches ifort behavior
        // where I/O statements inside function calls within WRITE create
        // a record break without outputting values.
        //
        // EXCEPT to the DEFINED-I/O internal unit.  That unit has no
        // stream at all: its transfer must reach the running procedure's
        // FRAME (``internal_io_end`` reads ``fr->text``), and a defined-I/O
        // procedure's OWN transfers are BY DEFINITION nested — the
        // procedure is called from inside a WRITE statement, so
        // ``f2c_write_depth`` is already 1 when its body writes.  Skipping
        // the frame for them dropped every line the procedure produced:
        // measured on gap_dg_pr107872's ``recursive subroutine write_t``,
        // where the frame's ``text`` was 0 bytes at ``internal_io_end``
        // and the internal file came back blank.  The frame arm below is
        // the ONLY place that stream is filled, so it has to run here.
        if (unit_num == internal_unit_number && internal_io_top) {
            internal_io_frame* _fr = internal_io_top;
            if (_fr->fp) {
                fflush(_fr->fp);
                if (_fr->buf && _fr->size) {
                    size_t _len = _fr->size;
                    if (_len && _fr->buf[_len - 1] == '\n') --_len;
                    _fr->text.append(_fr->buf, _len);
                }
            }
            return;
        }
        //
        // When the nested write targets a unit whose outer record is
        // still mid-assembly in the user-space buffer (unformatted
        // WRITE with a same-unit WRITE inside its item list), the break
        // belongs INSIDE that record — append it to the buffer so the
        // outer builder finalizes it with correct markers.  Writing it
        // to the FILE* would strand it before the buffered record and
        // break the record-marker chain.
        if (fp && unit_num > 0) {
            bool _appended = false;
            try {
                auto& _i = U.get_info(unit_num);
                if (_i.unf_record_active) {
                    const char _nl = '\n';
                    _i.unf_buf.insert(_i.unf_buf.end(), &_nl, &_nl + 1);
                    _appended = true;
                }
            } catch (...) {}
            if (!_appended) {
                if (!fmt && _advancing()) write_end_record_fp(fp);
                else if (!fmt) {}
                else fprintf(fp, "\n");
            }
        } else if (fp) {
            if (!fmt && _advancing()) write_end_record_fp(fp);
            else if (!fmt) {}
            else fprintf(fp, "\n");
        }
        _flush_batched();
        if (fp) fflush(fp);
        return;
    }
    if (_rejected) {
        // Refused before any transfer: report the condition's own code
        // and message, and write nothing.
        //
        // It RETURNS here, because every later arm of this finalization
        // would report a DIFFERENT condition about the same statement.
        // A refused statement has no unit at all (its builder was made
        // with fp == nullptr, which is what makes the refusal reachable
        // for a unit number no connection could have), so falling
        // through overwrote the specific code with the generic "no
        // connection" one — measured: gap_dg_iostat_4's ``write(huge_unit,
        // iostat=i, iomsg=str)`` answered 5007 where the reference says
        // 5005, and the test's ``if (i /= 5005) STOP 1`` fired.
        write_error = true;
        iostat_ptr.assign(_reject_code);
        iomsg_ptr.assign(_reject_msg);
        _discard_batching();
        return;
    }
    // ── The DEFINED-I/O internal unit ──
    // The statement's formatted text belongs to the frame the
    // defined-I/O procedure is running under, not to any file.  A
    // statement's own record terminator is dropped: transfers to this
    // unit accumulate in ONE record (measured on gfortran; see
    // runtime/unit_manager.h), while the record breaks the FORMAT
    // carries ('/' → '\n') stay in the text.
    if (unit_num == internal_unit_number) {
        _flush_batched();
        internal_io_frame* _fr = internal_io_top;
        if (_fr && fp) {
            fflush(fp);
            size_t _n = _fr->size;
            const char* _p = _fr->buf;
            if (_n && _p) {
                size_t _len = _n;
                const bool _advancing =
                    !(advance_val && std::strcmp(advance_val, "NO") == 0);
                if (_advancing && _len && _p[_len - 1] == '\n') --_len;
                _fr->text.append(_p, _len);
            }
            iostat_ptr.assign(0);
        }
        return;
    }
    if (!fp) { write_error = true; iostat_ptr.assign(5007); return; }
    // Check write access.  Asked of the unit the TRANSFER resolved to,
    // not of the spelling: a negative unit is not a connection of its
    // own on this compiler (``get_transfer_fp`` sends it to the
    // preconnected output, see the note there), so ``can_write(unit_num)``
    // found no such open unit and refused a transfer the reference
    // performs — measured: gap_dg_negative_unit's ``write(unit=-1)``,
    // which printed nothing and reported 47 where ifort prints " Hello"
    // and reports 0.  A unit that IS a connection keeps its own answer;
    // only the unresolved case falls back to the stream's.
    if (unit_num != internal_unit_number
            && !U.can_write(unit_num)
            && !(unit_num < 0 && U.can_write(6))) {
        write_error = true;
        // Compiler-specific iostat values: gfortran uses 5007, ifort uses 47
#ifdef F2C_COMPILER_IFORT
        iostat_ptr.assign(47);
#else
        iostat_ptr.assign(5007);
#endif
        _discard_batching();
        // Drop the partially assembled buffered record (it was never
        // finalized); keep any earlier complete records.
        if (_unf_record_start >= 0) {
            try {
                U.get_info(unit_num).unf_buf.resize((size_t)_unf_record_start);
                U.get_info(unit_num).unf_record_active = false;
            } catch (...) {}
            _unf_record_start = -1;
            _unformatted_data_start = -1;
        }
        return;  // silently skip writes to read-only units
    }
    if (is_unformatted) {
        // ── RECL= as the MAXIMUM RECORD LENGTH (F2018 12.5.6.3) ──
        // On a SEQUENTIAL connection RECL= states the largest record the
        // connection accepts, and a WRITE whose record is longer is an
        // I/O error, not a silently written oversized record: measured on
        // gfortran 15.2 with this project's flags, ``open(10,
        // form="unformatted", access="sequential", recl=16)`` followed by
        // ``write(10, iostat=ios) array`` (five REALs, 20 bytes) answers
        // ios == 5016.  ``info.recl`` is byte-normalized for an
        // unformatted connection (see ``open_unit``), so the comparison
        // is byte-for-byte and needs no per-compiler conversion here.
        {
            long _written = -1;
            if (_unf_record_start >= 0) {
                try {
                    _written = (long)U.get_info(unit_num).unf_buf.size()
                               - _unformatted_data_start;
                } catch (...) {}
            } else if (_unformatted_data_start >= 0) {
                long _pos = ftell(fp);
                if (_pos >= 0) _written = _pos - _unformatted_data_start;
            }
            if (_written > 0) {
                int _recl = 0;
                bool _seq = false;
                try {
                    _recl = U.get_info(unit_num).recl;
                    _seq = U.get_info(unit_num).is_sequential;
                } catch (...) {}
                if (_recl > 0 && _written > (long)_recl) {
                    write_error = true;
                    if (_seq) {
                        // gfortran's record-too-long code; ifort's
                        // generic record error, the same mapping the
                        // READ side already records for a short record
                        // (5016 / 36).
#ifdef F2C_COMPILER_IFORT
                        iostat_ptr.assign(36);
#else
                        iostat_ptr.assign(5016);
#endif
                        iomsg_ptr.assign(
                            "I/O past end of record on unformatted file");
                    } else if (rec_num != 0) {
                        // A DIRECT record is fixed-length: a longer
                        // transfer is refused (gfortran 5015).
#ifdef F2C_COMPILER_IFORT
                        iostat_ptr.assign(36);
#else
                        iostat_ptr.assign(5015);
#endif
                        iomsg_ptr.assign(
                            "Write exceeds length of DIRECT access record");
                    }
                    // The refused record is not written: drop the bytes
                    // assembled for it and leave the unit unpositioned.
                    if (_unf_record_start >= 0) {
                        try {
                            auto& _i = U.get_info(unit_num);
                            _i.unf_buf.resize((size_t)_unf_record_start);
                            _i.unf_record_active = false;
                        } catch (...) {}
                    } else if (_unformatted_data_start >= 0) {
                        fseeko(fp, (off_t)(_unformatted_data_start
                                           - (long)sizeof(int32_t)),
                               SEEK_SET);
                    }
                    _unf_record_start = -1;
                    _unformatted_data_start = -1;
                    return;
                }
            }
        }
        if (_unf_record_start >= 0 && rec_num == 0) {
            // Buffered sequential record: finalize the markers entirely
            // in memory — append the end marker and fix up the header
            // placeholder with a memcpy.  No syscalls: the record hits
            // the file at the next sync point (buffer overflow / CLOSE
            // / REWIND / READ switch / formatted write on the unit).
            auto& info = U.get_info(unit_num);
            long _data_size = (long)info.unf_buf.size() - _unformatted_data_start;
            int32_t _sz = (int32_t)_data_size;
            const char* _sp = reinterpret_cast<const char*>(&_sz);
            info.unf_buf.insert(info.unf_buf.end(), _sp, _sp + sizeof(int32_t));
            std::memcpy(info.unf_buf.data() + _unf_record_start, &_sz, sizeof(int32_t));
            info.unf_record_active = false;  // record complete; flushable
            // Logical end-of-data position for boundary tracking
            long _end = info.unf_buf_end();
            if (_end >= 0) {
                try { U.get_info(unit_num).unformatted_rec_end = _end; } catch (...) {}
            }
            _unf_record_start = -1;
            _unformatted_data_start = -1;
            // Mixed build: a unit opened by C++ carries a SECOND
            // connection registered with the Fortran runtime (open_unit
            // → register_with_fortran_runtime).  Publish the buffered
            // record's LOGICAL end so a later Fortran WRITE/READ on the
            // unit continues after it instead of starting at offset 0
            // and overwriting it (gap_unf_stime_roundtrip — the FILE_OPEN
            // STIME record clobbered by the LINK4 data WRITE).  The
            // records are still in the user-space buffer (not yet on the
            // file), so this is a position-only FSEEK — no close+reopen
            // size-cache refresh, which would cost an open/close syscall
            // pair per record (formatted writes use sync_position_to_fortran
            // because they hit the file immediately).
            if (_end >= 0 && info.registered_with_fortran) {
                f2c_sync_fortran_logical_position(unit_num, fp, _end);
                // Record the published position so the next statement's
                // pull (sync_position_from_fortran) can short-circuit its
                // fseeko — without this last_published_pos stayed -1 for
                // buffered-unformatted chains and every statement did a
                // redundant lseek (WRITE_MATRIX_1: one unformatted WRITE
                // per sparse-matrix term).
                try { U.get_info(unit_num).last_published_pos = _end; }
                catch (...) {}
            }
            // Adopted / Fortran-registered units AGGREGATE like native
            // units (landed at sync points: 64 KiB overflow, CLOSE /
            // REWIND / READ switch / formatted write on the unit /
            // close_unit / atexit).  Per-record landing was removed
            // because 15M fflush syscalls still exceed the 60s
            // benchmark threshold (i8: 65s).  The caller of a converted
            // WRITE routine must CLOSE through converted C++ (FILE_CLOSE
            // converted) or land the buffer explicitly; a Fortran CLOSE
            // on its own fd cannot see the user-space buffer.
            iostat_ptr.assign(0);
            return;
        }
        if (_unformatted_data_start >= 0 && rec_num == 0) {
            // Finalize record markers: write end marker, then fix up header marker
            // STREAM access has no record markers — just record the file position.
            if (_is_stream()) {
                long _pos = ftell(fp);
                if (_pos >= 0) {
                    try { U.get_info(unit_num).unformatted_rec_end = _pos; } catch (...) {}
                }
            } else {
                long _data_end = ftell(fp);
                int32_t _data_size = (int32_t)(_data_end - _unformatted_data_start);
                // Write end marker (same as header)
                fwrite(&_data_size, sizeof(int32_t), 1, fp);
                // Seek back to header marker and write actual data size
                long _file_end = ftell(fp);
                fseeko(fp, _unformatted_data_start - sizeof(int32_t), SEEK_SET);
                fwrite(&_data_size, sizeof(int32_t), 1, fp);
                // Seek back to end for subsequent appending
                fseeko(fp, _file_end, SEEK_SET);
                // Record file position for boundary tracking
                try { U.get_info(unit_num).unformatted_rec_end = _file_end; } catch (...) {}
            }
        } else {
            // DIRECT access (rec_num != 0): pad the current record out
            // to RECL bytes so the physical file layout matches what the
            // Fortran runtime writes — fixed-length records, gfortran
            // pads the tail with zero bytes.  Without this, a mixed
            // build's Fortran READ of the same file mis-seeks and
            // INQUIRE(SIZE=) reports the unpadded data size.
            if (rec_num != 0) {
                long _pos = ftell(fp);
                if (_pos >= 0) {
                    try {
                        auto& _info = U.get_info(unit_num);
                        if (_info.recl > 0) {
                            long _rec_start = (long)(rec_num - 1) * _info.recl;
                            // A DIRECT record is FIXED-length: a longer
                            // transfer is refused, not truncated to the
                            // RECL — gfortran answers 5015 and leaves
                            // the record unwritten.  The bytes belong to
                            // this record alone (each direct WRITE seeks
                            // to its own record), so the overrun is
                            // measured from the record start.
                            long _need = _rec_start + _info.recl - _pos;
                            if (_need > 0) {
                                static const char _zero[128] = {0};
                                while (_need > 0) {
                                    long _w = _need > (long)sizeof(_zero)
                                                  ? (long)sizeof(_zero) : _need;
                                    fwrite(_zero, 1, (size_t)_w, fp);
                                    _need -= _w;
                                }
                            }
                        }
                    } catch (...) {}
                }
            }
            // No data written or direct access: just record position
            long _pos = ftell(fp);
            if (_pos >= 0) {
                try { U.get_info(unit_num).unformatted_rec_end = _pos; } catch (...) {}
            }
        }
        // A refused DIRECT transfer already stated its own code (5015)
        // and message; a clean statement reports 0.
        if (!write_error) iostat_ptr.assign(0);
        fflush(fp);
        // Mixed build: C++ DIRECT writes behind a gfortran runtime
        // connection leave its cached file size stale (INQUIRE SIZE=0,
        // READ "Non-existing record number").  Re-register the
        // connection so a subsequent Fortran INQUIRE/READ sees the real
        // file size.  Weak-symbol gated; no-op for pure-C++/ifort.
        if (rec_num != 0) {
            U.sync_fortran_runtime_connection(unit_num);
        }
#if defined(F2C_MIXED_BUILD)
        else {
            // Mixed build: unbuffered unformatted writes (STREAM and
            // unbuffered SEQUENTIAL) bypass the buffered-sequential
            // publish path above.  Publish the post-write position to
            // the Fortran runtime so the next statement's pull does
            // not rewind to the runtime's stale offset and overwrite
            // what was just written (gap_mixed_stream_write_overwrite).
            long _pos = ftell(fp);
            if (_pos >= 0) U.sync_position_to_fortran(unit_num, _pos);
        }
#endif
        return;
    }
    if (rec_num != 0) {
        // Direct access: position past the record, no newline
        auto& info = U.get_info(unit_num);
        if (info.recl > 0 && fp) {
            fseeko(fp, (off_t)rec_num * info.recl, SEEK_SET);
        }
        if (fflush(fp) != 0) {
            write_error = true;
            iostat_ptr.assign(5007);
        } else {
            iostat_ptr.assign(0);
        }
        return;
    }
    if (!fmt) {
        // List-directed: terminate the record.
        //
        // ADVANCE='NO' leaves it OPEN so the NEXT statement continues it
        // (gap_dg_pr106731's ``print *, 'n=',n,automatic`` is ONE record
        // on both reference compilers, and the pieces of a list-directed
        // statement carrying a defined-I/O item are emitted as separate
        // statements joined by exactly this flag).  The list-directed
        // field writer ends its output with the value SEPARATOR, which is
        // right only when the record ends there: a continuing piece owes
        // the same separator at its START, which is what the next piece's
        // leading field would otherwise be missing (measured: the two
        // pieces came out as ``1dummy``).
        if (_advancing()) {
            write_end_record_fp(fp);
        } else {
            _owe_separator();
        }
    } else {
        if (!fmt_parsed) {
            // No items were written (format has only literal text).
            // The cleaned literal bytes are a pure function of *fmt*:
            // memoize them so repeated WRITE('...') statements (the
            // MYSTRAN verbose-literal pattern) parse once instead of on
            // every statement.
            fmt_parsed = true;
            _fmt_no_data = true;
            if (const std::string* _lit = no_data_literal_cached(fmt)) {
                trailing = *_lit;   // copy — trailing may be mutated by wrap
            } else {
                // Cache full (4096): fall back to a fresh parse.
                pf_full = fortran_format_to_printf(fmt);
                while (!pf_full.empty() && (pf_full.back() == '\n' || pf_full.back() == '\r'))
                    pf_full.pop_back();
                // Strip group boundary markers AND printf format specifiers
                // (e.g. %3d, %8.4f) since no data-driven specs will consume
                // them and they'd leak into output as literal text.
                {
                    std::string clean;
                    for (size_t _i = 0; _i < pf_full.size(); ) {
                        char c = pf_full[_i];
                        if (c == '\x02' || c == '\x03' || c == '\x04' || c == '\x05' || c == '\x06' || c == '\x07') {
                            _i++;
                        } else if (c == '%') {
                            if (_i + 1 < pf_full.size() && pf_full[_i + 1] == '%') {
                                // Escaped literal '%' (printf %%): keep one
                                // literal '%' in the cleaned text.
                                clean += '%';
                                _i += 2;
                            } else {
                                // Skip the entire printf format specifier: %[flags][width][.precision]spec
                                _i++;  // skip %
                                while (_i < pf_full.size() && (pf_full[_i] == '-' || pf_full[_i] == '+' ||
                                       pf_full[_i] == ' ' || pf_full[_i] == '#' || pf_full[_i] == '0'))
                                    _i++;
                                while (_i < pf_full.size() && pf_full[_i] >= '0' && pf_full[_i] <= '9')
                                    _i++;
                                if (_i < pf_full.size() && pf_full[_i] == '.') {
                                    _i++;
                                    while (_i < pf_full.size() && pf_full[_i] >= '0' && pf_full[_i] <= '9')
                                        _i++;
                                }
                                if (_i < pf_full.size() && std::isalpha((unsigned char)pf_full[_i]))
                                    _i++;  // skip conversion specifier
                            }
                        } else {
                            clean += c;
                            _i++;
                        }
                    }
                    trailing = clean;
                }
            }
            // A pure-literal no-data record (no \x08 positioning or \x01
            // data markers in the cleaned text) can be bulk-written in one
            // fwrite — the \n characters are ordinary record breaks and
            // no column tracking is in play (no tabs were ever pending).
            _no_data_pure = detail::literal_bytes_are_pure(trailing);
        }
        // Output trailing literal text (e.g. ')' after last %s).
        // On the original record, trailing is output when all specs consumed.
        // On wrapped records, iter_trailing is output for each completed
        // group iteration when the full trailing is not yet reachable.
        if (_fmt_no_data) {
            // No data items were provided: output the entire cleaned format
            // (literal text only, no % specifiers) as trailing text.
            // The trailing text already includes record-boundary newlines
            // from the format (e.g. // at the start), so no extra \n needed.
            if (!trailing.empty()) {
                if (_no_data_pure && !trailing.empty()) {
                    // Bulk path: contiguous literal text + record-break
                    // newlines.  fwrite the whole span in one call; each
                    // '\n' is a plain record break identical to
                    // _emit_fmt_text's _fmt_end_record (no high-water / tab
                    // state, since no \x08 marker was ever present).
                    const char* _d = trailing.data();
                    const char* _end = _d + trailing.size();
                    const char* _run = _d;
                    for (const char* s = _d; s != _end; ++s) {
                        if (*s == '\n') {
                            if (s != _run) fwrite(_run, 1, (size_t)(s - _run), fp);
                            _fmt_end_record(fp);
                            _run = s + 1;
                        }
                    }
                    if (_run != _end) fwrite(_run, 1, (size_t)(_end - _run), fp);
                } else {
                    _emit_fmt_text(fp, trailing.c_str());
                }
            }
        } else if (fmt_parsed && item_index < nspec) {
            // Fewer values than format specifiers.
            // Colon check: the run at this spec may BEGIN with a colon
            // edit descriptor (`spec_prefix_colons[item_index]`), in which
            // case the I/O list is exhausted exactly there and format
            // control terminates: what precedes the colon in the run is
            // part of the record, what follows is not (F2018 13.8.1.4).
            // This per-run answer is what makes a REPEATED group's colon
            // work for every iteration — the single `colon_spec` records
            // only the first one (gap_dg_substr_4).
            const auto& _pref3 = _prefixes();
            const int _pcolon = item_index < (int)spec_prefix_colons.size()
                ? spec_prefix_colons[item_index] : -1;
            if (_pcolon >= 0) {
                if (_pcolon > 0)
                    _emit_fmt_text(fp, _pref3[item_index].substr(0, (size_t)_pcolon).c_str());
            } else {
                // Output any remaining spec's prefix since Fortran always
                // outputs string literals that precede an unfilled data
                // descriptor — regardless of wrap state. The old guard
                // When there are remaining (unfilled) format specifiers, output
                // the next spec's prefix. For non-grouped formats (group_size==0),
                // always output the prefix for any remaining spec (matches
                // Fortran reversion where all remaining prefixes are emitted).
                // For grouped formats, only emit the prefix at iteration
                // boundaries (consumed % group_size == 0), since partial
                // group iterations should not emit the next spec's prefix.
                // Additionally, skip the prefix if it matches iter_trailing
                // (literal text that will be output separately), to avoid
                // duplicating it in the destructor.
                bool _at_group_boundary = (group_size == 0) ||
                    ((item_index - data_spec_start) % group_size == 0);
                if (_at_group_boundary && !_pref3[item_index].empty()) {
                    bool _is_iter_literal = !iter_trailing.empty() &&
                        _pref3[item_index] == iter_trailing &&
                        group_size > 0;
                    if (!_is_iter_literal)
                        _emit_fmt_text(fp, _pref3[item_index].c_str());
                }
                // Output trailing text only if the group iteration is
                // complete (consumed items = group_size when applicable,
                // or all remaining specs are filled for non-group formats).
                bool incomplete_iter = ever_wrapped && (
                    (group_size > 0 && (item_index - data_spec_start) % group_size != 0) ||
                    (group_size == 0 && item_index < nspec)
                );
                if (!trailing.empty() && !trailing_emitted && !incomplete_iter)
                    _emit_fmt_text(fp, trailing.c_str());
            }
        } else if (fmt_parsed && !trailing.empty() && item_index >= nspec) {
            // The colon (F2018 13.8.1.4): the I/O list ended before any
            // item reached it, so only the part of the trailing run that
            // precedes the colon belongs to the record.  The "fewer items
            // than specifiers" branch below carries the same test; with a
            // repeated group the item count can reach nspec without ever
            // consuming the spec after the colon — measured,
            // `write(*,'("A",2(I0,","),:,"B")') 7, 8` printed a trailing
            // "B" where gfortran stops at the colon (and the group's own
            // literal, which precedes it, must survive).  `trailing_colon`
            // is the colon in THIS run, so a repeated group's last
            // iteration terminates here too.
            if (trailing_colon >= 0)
                _emit_fmt_text(fp, trailing.substr(0, (size_t)trailing_colon).c_str());
            else if (colon_spec >= 0 && !colon_satisfied)
                _emit_fmt_text(fp, trailing.substr(0, (size_t)colon_trailing_len).c_str());
            else
                _emit_fmt_text(fp, trailing.c_str());
        } else if (ever_wrapped && group_size > 0 && !iter_trailing.empty()) {
            int consumed = item_index - data_spec_start;
            if (consumed > 0 && consumed % group_size == 0) {
                // iter_trailing is the group's own between-iteration
                // literal; it lies BEFORE the colon whenever the colon
                // follows the group, in which case it is still emitted.
                _emit_fmt_text(fp, iter_trailing.c_str());
            }
        }
        if (!advance_val || strcasecmp(advance_val, "NO") != 0) {
            // Formatted with ADVANCE='YES': emit newline — at the end of
            // the record, which a preceding non-advancing Tn write may
            // have left PAST this statement's output (see
            // UnitInfo::record_end).
            if (unit_num > 0) {
                long _pad = -1;
                try { _pad = U.get_info(unit_num).record_pad; }
                catch (...) {}
                if (_pad >= 0 && fp) {
                    long _cur = ftell(fp);
                    if (_pad > _cur) fseek(fp, _pad, SEEK_SET);
                }
            }
            _fmt_end_record(fp);
        } else if (_batched && _ms_high_water > 0
                   && ftell(fp) < _ms_high_water) {
            // ADVANCE='NO' after a Tn OVERWRITE: the record's bytes past
            // the cursor belong to it (they were written earlier in THIS
            // statement), so they are flushed — but the NEXT transfer
            // continues the record at the cursor, not at the record's
            // end.  Measured against gfortran 15: ``write(10,'(a,t1,a)',
            // advance='no') 'xxxxxxxxx','abc'`` leaves "abcxxxxxx" and
            // the following ``write(10,'(a)') 'def'`` makes it
            // "abcdefxxx" — the transfer resumes at column 4
            // (gap_dg_fmt_t_4).  Without this the next statement
            // appended at the high-water mark and the record read back
            // as "abcxxxxxxdef".
            _nonadv_cursor = ftell(fp);
            _nonadv_len = _ms_high_water;
        }
        // Record the OPEN-record state for CLOSE (F2018 12.6.2.3: a
        // non-advancing WRITE that is not followed by a further
        // transfer leaves the record unterminated, and CLOSE of a
        // sequential formatted unit terminates it).  Tracked on the
        // UNIT, not per builder: the state has to survive to the later
        // CLOSE statement on the same unit.
        if (unit_num > 0) {
            U.get_info(unit_num).record_open =
                (advance_val && strcasecmp(advance_val, "NO") == 0);
            if (!U.get_info(unit_num).record_open)
                U.get_info(unit_num).record_pad = -1;
        }

    }
    // Flush the batched statement output to the real fp (one fwrite), then
    // the rest of the finalization operates on the real stream.
    _flush_batched();
#if defined(F2C_MIXED_BUILD)
    // Mixed build: the native-Fortran runtime owns a SECOND connection
    // to the file and must observe every record's bytes + published
    // position immediately, so the historical per-statement
    // fflush + ftell + sync path below is REQUIRED (never the deferred
    // pure-append fast path, which would strand bytes invisible to it).
    if (fp != stdout && fp != stderr && unit_num > 0) {
        if (fflush(fp) != 0) {
            write_error = true;
            iostat_ptr.assign(5007);
        } else {
            iostat_ptr.assign(0);
        }
        if (ferror(fp)) { write_error = true; iostat_ptr.assign(5007); }
        long _pos = ftell(fp);
        long _cached_end = -1;
        try { _cached_end = U.get_info(unit_num).seq_trunc_end; }
        catch (...) {}
        if (_pos > 0 && _cached_end >= 0 && _pos < _cached_end) {
            int _tmp = ftruncate(fileno(fp), _pos);
            (void)_tmp;
        } else if (_pos > 0 && _cached_end < 0) {
            int _tmp = ftruncate(fileno(fp), _pos);
            (void)_tmp;
        }
        try { U.get_info(unit_num).seq_trunc_end = _pos; } catch (...) {}
        if (_pos >= 0) U.sync_position_to_fortran(unit_num, _pos);
    } else {
        if (fflush(fp) != 0) {
            write_error = true;
            iostat_ptr.assign(5007);
        } else {
            iostat_ptr.assign(0);
        }
        if (ferror(fp)) { write_error = true; iostat_ptr.assign(5007); }
    }
#else
    if (fp != stdout && fp != stderr && unit_num > 0) {
        // ── Pure-append formatted-sequential fast path ──
        // Once a formatted SEQUENTIAL unit is established as a pure
        // monotonic append (UnitInfo::fmt_append_pos >= 0), every
        // statement extends the file by exactly _last_flush_len bytes.
        // Track that offset in USERSpace and skip BOTH the per-statement
        // fflush(fp) (a write(2) syscall) and the ftell(fp) used for
        // truncation (an lseek(2) syscall).  The data lands in the
        // FILE*'s stdio buffer and is flushed at buffer-full / CLOSE —
        // exactly gfortran's buffering (200k formatted writes → 391
        // write syscalls vs the C++ path's 200k write + 200k lseek).
        // Only compiled in pure-C++ builds (!F2C_MIXED_BUILD): nothing
        // external observes the file mid-run.  Also excluded when an
        // in-process reposition happened (REWIND/BACKSPACE/READ reset
        // fmt_append_pos to -1, falling back to the exact slow path
        // below).
        long _append_pos = -1;
        bool _fast = false;
        try {
            auto& _u = U.get_info(unit_num);
            _append_pos = _u.fmt_append_pos;
            if (_append_pos >= 0) {
                // Pure append: new end = tracked pos + this statement's bytes.
                long _new_pos = _append_pos + (long)_last_flush_len;
                _u.seq_trunc_end = _new_pos;
                _u.fmt_append_pos = _new_pos;
                _fast = true;
            }
        } catch (...) {}
        if (_nonadv_cursor >= 0 && fp) {
            // ── Non-advancing Tn statement: the transfer cursor is INSIDE
            // the record ──
            // The flush above left the file at the record's END and the
            // record's trailing bytes are already written, so nothing is
            // truncated here.  What moves is the NEXT transfer's start:
            // gfortran continues a non-advancing record at its cursor
            // (`write(10,'(a,t1,a)',advance='no') 'xxxxxxxxx','abc'`
            // followed by `write(10,'(a)') 'def'` yields "abcdefxxx";
            // gap_dg_fmt_t_4).  _nonadv_cursor / _nonadv_len are this
            // statement's memstream coordinates — cursor column and
            // record length — so the seek-back is their difference.
            long _end = ftell(fp);
            long _cursor = _end - ((long)_nonadv_len - _nonadv_cursor);
            if (_cursor < 0) _cursor = 0;
            fflush(fp);
            if (fseek(fp, _cursor, SEEK_SET) == 0) {
                iostat_ptr.assign(0);
            } else {
                write_error = true;
                iostat_ptr.assign(5007);
            }
            try {
                auto& _u = U.get_info(unit_num);
                _u.seq_trunc_end = _end;     // the file IS this long
                _u.fmt_append_pos = _cursor; // next transfer resumes here
                // The record stays open; its terminator belongs at its
                // CURRENT end (the bytes past the cursor are its own).
                _u.record_pad = (long)_nonadv_len - _nonadv_cursor;
            } catch (...) {}
        } else if (!_fast) {
            // ── General path: fflush + ftell + truncate (first write on
            // the unit, or after a reposition).  Exactly the historical
            // behavior — Fortran sequential semantics: a write that lands
            // BEFORE the cached file end truncates the old tail.
            if (fflush(fp) != 0) {
                write_error = true;
                iostat_ptr.assign(5007);
            } else {
                iostat_ptr.assign(0);
            }
            // Check if write errors occurred
            if (ferror(fp)) { write_error = true; iostat_ptr.assign(5007); }
            long _pos = ftell(fp);
            long _cached_end = -1;
            try { _cached_end = U.get_info(unit_num).seq_trunc_end; }
            catch (...) {}
            if (_pos > 0 && _cached_end >= 0 && _pos < _cached_end) {
                // Overwrite of prior bytes (write landed before the cached
                // file end): Fortran sequential semantics drop the old tail.
                // pos >= cached end needs NO syscall — the file is exactly
                // cached_end long (pure append) or the write extended it
                // past a position no old byte ever occupied.  Before the
                // first write on the unit (cached_end == -1) the file may
                // hold old content, so the first statement still truncates.
                int _tmp = ftruncate(fileno(fp), _pos);
                (void)_tmp;
            } else if (_pos > 0 && _cached_end < 0) {
                int _tmp = ftruncate(fileno(fp), _pos);
                (void)_tmp;
            }
            try { U.get_info(unit_num).seq_trunc_end = _pos; } catch (...) {}
            // Establish/refresh the pure-append tracker.  _pos is the
            // real file offset after this statement (the fflush above
            // made it observable); a later statement may take the fast
            // path only while writes stay monotonic appends.
            try { U.get_info(unit_num).fmt_append_pos = _pos; } catch (...) {}
            // Mixed build: a unit opened by C++ carries a SECOND connection
            // registered with the Fortran runtime (open_unit →
            // register_with_fortran_runtime).  Publish the C++ write
            // position so a later Fortran WRITE/READ on the unit continues
            // after this record instead of overwriting it from offset 0
            // (gap_open_fortran_write_overwrite; also applies to adopted
            // units, whose logical position the runtime owns).
            if (_pos >= 0) U.sync_position_to_fortran(unit_num, _pos);
        }
    } else {
        // stdout / stderr / no unit: keep the historical behavior
        // (fflush so console output is line-visible).
        if (fflush(fp) != 0) {
            write_error = true;
            iostat_ptr.assign(5007);
        } else {
            iostat_ptr.assign(0);
        }
        // Check if write errors occurred
        if (ferror(fp)) { write_error = true; iostat_ptr.assign(5007); }
    }
#endif  // !F2C_MIXED_BUILD: deferred pure-append fast path
}

#endif  // !F2C_RT_EXTERN_DECL

// ── Factory functions ──────────────────────────────────────────

// f2c_sync_position_from_fortran() (declared in unit_manager.h) flushes
// the Fortran runtime's buffer and pulls its logical position into the
// C++ stream before C++ writes, preventing interleaving and stale-offset
// overwrites when both C++ and Fortran write to the same unit.

// A WRITE is a data transfer: it ends the "just rewound, still at BOF" state
// that INQUIRE(POS=) reports as character 1 (round-26 audit O3).  Called from
// every write(int, ...) factory, which is where the conversion's
// `f2c::write(u,fmt), values...` statement begins.
inline void _mark_write_transfer(int unit) {
    if (unit > 0) units().clear_rewind_pos(unit);
}

write_builder write(int unit);
#if !defined(F2C_RT_EXTERN_DECL)
F2C_RT_INLINE __attribute__((noinline)) write_builder write(int unit) {
    _mark_write_transfer(unit);
    f2c_sync_position_from_fortran(unit);
    // Auto-detect unformatted mode from unit info.  A POINTER probe, not
    // get_info(): this path only branches on `is_unformatted`, and taking a
    // reference forced a UnitInfo copy per WRITE (the unknown-unit answer is
    // not the caller's object).  The try/catch was dead as well - no callee
    // in this chain throws.
    UnitManager& U = units();
    UnitInfo* _ip = U.find_info(unit);
    if (_ip && _ip->is_unformatted) {
        return write_builder(U.get_transfer_fp(unit), unit, true);
    }
    return write_builder(U.get_transfer_fp(unit), unit);
}
#endif

write_builder write(int unit, const char* fmt);
#if !defined(F2C_RT_EXTERN_DECL)
F2C_RT_INLINE write_builder write(int unit, const char* fmt) {
    _mark_write_transfer(unit);
    f2c_sync_position_from_fortran(unit);
    return write_builder(units().get_transfer_fp(unit), fmt, unit);
}
#endif

// ── Unit number that does not fit the unit table ──
// UNIT= is a scalar-int-expr, so an INTEGER(8) operand can name a value no
// unit may be (``2_8*int(huge(0_4),kind=8)+9_8``).  Converting it to int
// silently wrapped to a small unit number and the WRITE "succeeded" on the
// wrong unit.  A value that fits keeps the ordinary path; one that does not
// is refused with the reference compiler's ERROR_UNIT (5005) and its
// message, and no data is written.  The template is constrained to integer
// types WIDER than the unit parameter so it never competes with
// ``write(int)`` for an int operand.
template<typename U, std::enable_if_t<std::is_integral_v<U>
                                      && (sizeof(U) > sizeof(int)), int> = 0>
inline write_builder write(U unit) {
    if (unit == internal_unit_number)
        return write(static_cast<int>(internal_unit_number));
    // A NEGATIVE unit is not "too large" — it is a unit number the transfer
    // path answers differently than the range test assumes.  Under ifort such
    // a transfer reaches the preconnected output (see ``get_transfer_fp``),
    // so it must be forwarded to the int path instead of refused with 5005;
    // the reference test's own UNIT is an INTEGER(8) under -i8, which is how
    // this overload came to be the one that ran (measured:
    // gap_dg_negative_unit i8, where the i4 config already passed).
    if (unit >= 0 && (long long)unit <= 0x7fffffffLL)
        return write(static_cast<int>(unit));
#ifdef F2C_COMPILER_IFORT
    if (unit < 0)
        return write(static_cast<int>(unit));
#endif
    write_builder b(nullptr, -1);
    b._rejected = true;
    b._reject_code = 5005;
    b._reject_msg = "Unit number in I/O statement too large";
    return b;
}
template<typename U, std::enable_if_t<std::is_integral_v<U>
                                      && (sizeof(U) > sizeof(int)), int> = 0>
inline write_builder write(U unit, const char* fmt) {
    // The DEFINED-I/O internal unit is NEGATIVE (``internal_unit_number``)
    // and is not a connection at all: it is the running procedure's frame.
    // The range test below reads ``unit >= 0`` as "a real unit number", which
    // is right for every user unit and wrong for this one — the transfer was
    // rejected with 5005 ("Unit number in I/O statement too large") and the
    // frame never received the text.  Measured on gap_dg_pr107872, whose
    // ``write (unit, '(i2)')`` inside the defined-I/O procedure took THIS
    // overload because the procedure's ``unit`` dummy is ``f2c_i8`` under
    // ``-i8``; the identical program on an i4 build reaches
    // ``write(int, const char*)`` and was already green.
    if (unit == internal_unit_number)
        return write(static_cast<int>(internal_unit_number), fmt);
    if (unit >= 0 && (long long)unit <= 0x7fffffffLL)
        return write(static_cast<int>(unit), fmt);
    write_builder b(nullptr, fmt, -1);
    b._rejected = true;
    b._reject_code = 5005;
    b._reject_msg = "Unit number in I/O statement too large";
    return b;
}
template<typename U, typename Fmt,
         std::enable_if_t<std::is_integral_v<U>
                          && (sizeof(U) > sizeof(int))
                          && _is_scalar_char_fmt_v<Fmt>, int> = 0>
inline write_builder write(U unit, const Fmt& fmt) {
    if (unit == internal_unit_number)
        return write(static_cast<int>(internal_unit_number), fmt);
    if (unit >= 0 && (long long)unit <= 0x7fffffffLL)
        return write(static_cast<int>(unit), fmt);
    write_builder b(nullptr, _materialize_char_fmt(fmt), -1);
    b._rejected = true;
    b._reject_code = 5005;
    b._reject_msg = "Unit number in I/O statement too large";
    return b;
}

// ── Literal-direct formatted WRITE (overload of write) ──
// Lowering emits `f2c::write(unit, fmt, f2c::literal)` for WRITE(unit,
// '(literal text)') with NO data items and no advance=NO / rec / iostat /
// err / internal-file machinery — a compile-time-literal format whose
// emitted bytes are a pure function of it (memoized in
// no_data_literal_cached).  Same entry name as the data-carrying write;
// the trailing tag dispatches statically at compile time.
//
// The full write_builder route stages every statement through a shared
// memstream (acquire → emit → fflush → rewind → release) and re-runs the
// per-statement format machinery; measured 239M instructions for 4 literal
// WRITEs x 20k iterations (MYSTRAN verbose-label pattern) vs ~35M for this
// direct emit — the difference is the write_builder/batching overhead that
// the literal-only path never needs.
//
// Byte equivalence: the write_builder dtor's no-data path emits the cooked
// literal bytes and (advance=YES) one record-break newline — exactly
// fwrite(bytes) + one '\n' here (an internal '\n' in the cooked text is a
// plain record break under both routes, and the dtor unconditionally adds
// the final newline even when the cooked text ends with one).
//
// Safety: only the pure-append formatted-sequential state (fmt_append_pos
// >= 0, established by an earlier full write_builder finalize) is written
// directly, because there the position tracking is a pure add and no
// truncate/sync is needed.  Every other state — first write on the unit,
// unformatted/direct access, after a REWIND/BACKSPACE/READ reposition, a $
// advance-suppression, a cache miss, or a format whose cooked bytes carry a
// positioning/data marker — falls back to the full write_builder, which is
// byte-identical to today's behavior.  Mixed builds (F2C_MIXED_BUILD) need
// the per-statement sync the builder performs, so they always fall back.
struct literal_write_tag {};
inline constexpr literal_write_tag literal{};
inline void write(int unit, const char* fmt, literal_write_tag) {
#if defined(F2C_MIXED_BUILD)
    { write(unit, fmt); return; }
#else
    if (!fmt || format_has_dollar_control(fmt)) { write(unit, fmt); return; }
    UnitManager& U = units();
    FILE* fp = U.get_transfer_fp(unit);
    if (!fp) return;
    const std::string* lit = no_data_literal_cached(fmt);
    if (!lit || !detail::literal_bytes_are_pure(*lit)) {
        write(unit, fmt);
        return;
    }
    long append_pos = -1;
    try {
        auto& u = U.get_info(unit);
        append_pos = u.fmt_append_pos;
        if (append_pos >= 0) {
            size_t n = lit->size();
            if (n) fwrite(lit->data(), 1, n, fp);
            fputc('\n', fp);
            long new_pos = append_pos + (long)(n + 1);
            u.seq_trunc_end = new_pos;
            u.fmt_append_pos = new_pos;
            return;
        }
    } catch (...) {}
    // Not in the pure-append state (first write / repositioned / missing):
    // the full builder's general path establishes position tracking.
    write(unit, fmt);
#endif
}

// ── Hollerith format (INTEGER variable containing packed chars) ──
// Fortran:  INTEGER FMT;  DATA FMT/4H(a )/;  WRITE(6, FMT) val
// C++:      f2c::write(6, f2c_i4{...}), val;
// Decodes the integer's bytes as characters and builds a format string.
inline write_builder write(int unit, f2c_i4 fmt_val) {
    static thread_local char _fmt_buf[9];  // max 8 chars + NUL for i8
    uint64_t val = static_cast<uint64_t>(fmt_val);
    int len = 0;
    int last_non_space = -1;
    for (int i = 0; i < static_cast<int>(sizeof(fmt_val)); ++i) {
        char c = static_cast<char>((val >> (i * 8)) & 0xFF);
        if (c == '\0') break;
        _fmt_buf[i] = c;
        if (c != ' ') last_non_space = i;
    }
    len = last_non_space + 1;
    _fmt_buf[len] = '\0';
    _mark_write_transfer(unit);
    f2c_sync_position_from_fortran(unit);
    return write_builder(units().get_transfer_fp(unit), _fmt_buf, unit);
}

// ── Hollerith format from a numeric array ──
// Generic on the element type, and the element WIDTH is NOT the number of
// format characters: the array holds Hollerith constants, each packed into
// the low bytes of an element (``4H(I5`` in a REAL*8 array occupies 4 of the
// 8 bytes).  Reading sizeof(E) bytes per element would append the padding
// after each constant — which corrupted the format (a trailing space inside
// ``(I5 `` widened the field, so `` 42`` printed as ``42``).  Scan bytes
// until the element's own terminator, exactly as the Hollerith packer wrote
// them.
template<typename E, int N>
inline write_builder write(int unit, const f2c::arr<E, N>& fmt_arr) {
    static thread_local std::string _fmt_buf;
    _fmt_buf.clear();
    int cap = fmt_arr.capacity();
    for (int ai = 0; ai < cap; ++ai) {
        // Read the element's bytes AS BYTES.  A Hollerith constant is a
        // character sequence stored in the element's storage; how the packer
        // put it there differs by element type (bit shifts for an integral
        // element, a byte copy for a floating one), so reinterpreting the
        // element as an integer loses a floating element's characters
        // entirely.  memcpy is the inverse of either packing.
        unsigned char raw[sizeof(E)];
        E elem = fmt_arr(ai + 1);
        std::memcpy(raw, &elem, sizeof(E));
        for (int bi = 0; bi < static_cast<int>(sizeof(E)); ++bi) {
            char c = static_cast<char>(raw[bi]);
            if (c == '\0') break;
            _fmt_buf.push_back(c);
        }
    }
    _mark_write_transfer(unit);
    f2c_sync_position_from_fortran(unit);
    return write_builder(units().get_transfer_fp(unit), _fmt_buf.c_str(), unit);
}

// ── Hollerith format from f2c::fixed_arr<f2c_i4> ──
// SAVE-local format arrays (fixed_arr) can serve as the format spec the
// same way f2c::arr does; decode the packed Hollerith bytes back into a
// format string.  Mirrors the f2c::arr<f2c_i4, N> overload above.
template<int N>
inline write_builder write(int unit, const f2c::fixed_arr<f2c_i4, N>& fmt_arr) {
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
    _mark_write_transfer(unit);
    f2c_sync_position_from_fortran(unit);
    return write_builder(units().get_transfer_fp(unit), _fmt_buf.c_str(), unit);
}

// ── Hollerith format from REAL array ──
// NASTRAN stores format strings in REAL arrays (FF(1)=4H(I5): the
// characters are packed into the REAL bit pattern by f2c::hollerith
// <f2c_r4>).  Decode the bytes back into a format string.
template<int N>
inline write_builder write(int unit, const f2c::arr<f2c_r4, N>& fmt_arr) {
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
    _mark_write_transfer(unit);
    f2c_sync_position_from_fortran(unit);
    return write_builder(units().get_transfer_fp(unit), _fmt_buf.c_str(), unit);
}

// ── Hollerith format from fixed_arr<f2c_r4> (SAVE-local REAL format arr) ──
template<int N>
inline write_builder write(int unit, const f2c::fixed_arr<f2c_r4, N>& fmt_arr) {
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
    _mark_write_transfer(unit);
    f2c_sync_position_from_fortran(unit);
    return write_builder(units().get_transfer_fp(unit), _fmt_buf.c_str(), unit);
}

// ── Character array format ──
// Fortran:  CHARACTER*1 FMT(10);  DATA FMT/'(5I5)    '/;  WRITE(6, FMT) val
// C++:      f2c::write(6, fmt), val;
// A CHARACTER array may serve as the format specification: its elements
// are concatenated (in array order, each at its declared length) into a
// format string.  Trailing blanks in a format specification are ignored
// by the Fortran format processor, so they are trimmed here.
//
// The constraint is on the ELEMENT type, not on the container: what makes an
// array a format specification is that its elements are ``fstring<M>``.  An
// earlier version named the containers instead (``arr``, then ``fixed_arr``),
// so each new array family silently matched no overload — a CHARACTER dummy
// declared ``f2c::farrs_view`` made ``WRITE (L,FMT)`` a hard error in 1830-
// stem NASTRAN (mis/ofppnt.f: ``CHARACTER*1 FMT(1200)``).  Every container
// surface the concatenation needs.
template<typename Fmt,
         std::enable_if_t<_is_scalar_char_fmt_v<Fmt>, int> = 0>
inline write_builder write(int unit, const Fmt& fmt) {
    _mark_write_transfer(unit);
    f2c_sync_position_from_fortran(unit);
    return write_builder(units().get_transfer_fp(unit),
                         _materialize_char_fmt(fmt), unit);
}

template<typename FmtArr,
         typename E = std::decay_t<decltype(
             std::declval<const FmtArr&>().flat_elem(0))>,
         std::enable_if_t<!_is_scalar_char_fmt_v<FmtArr> && is_fstring<E>::value, int> = 0>
inline write_builder write(int unit, const FmtArr& fmt_arr) {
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
    _mark_write_transfer(unit);
    f2c_sync_position_from_fortran(unit);
    return write_builder(units().get_transfer_fp(unit), _fmt_buf.c_str(), unit);
}

// ── Unformatted WRITE helper ───────────────────────────────────
// Usage: f2c::write(10).unformatted(), val;
// The .unformatted() marks the builder; operator, writes binary.

// ── Internal WRITE (to CHARACTER variable) ─────────────────────
// Fortran:  WRITE(buf, '(i3)') num
// C++:      f2c::sprintf(buf, "(i3)"), num;
//
// Formats each value into a temp buffer, then assigns to the
// target fstring<N> (which space-pads).  No trailing newline.

// ── Fortran numeric field overflow, for the internal-WRITE path ──
//
// gfortran's rule for a numeric Fw.d / Iw field, measured:
//
//   natural form fits in w      -> right-justify it in the field
//   does not fit, but dropping the '0' before the decimal point makes it
//   fit                         -> that compact form (".000000", "-.000000")
//   otherwise                   -> the whole field becomes '*'
//
// The external-WRITE path already implements this (write_builder::
// _write_fortran_real / _write_fortran_int).  The internal path did a bare
// snprintf, so a value that did not fit was appended at full length and
// pushed the rest of the record right — measured F8.10 on 0.0, gfortran
// "********" against the generated "0.0000000000".
//
// Returns the field text, or an empty string when the spec is not a numeric
// field this function owns (a marker, %s, %c, or no width) — the caller then
// falls through to its generic snprintf.  A free function rather than another
// arm of the dispatch chain: that chain is a cascade of `if constexpr`, so an
// arm placed after `is_arithmetic_v` would be dead and one placed before it
// would have to be duplicated in the A-format branch.
#if !defined(F2C_RT_EXTERN_DECL)
F2C_RT_INLINE std::string _fmt_numeric_field(const char* spec, bool is_int,
                                             long long ival, double dval) {
    if (!spec || spec[0] != '%') return std::string();
    const char* q = spec + 1;
    bool plus = false;
    if (*q == '+' || *q == '-' || *q == ' ') { plus = (*q == '+'); q++; }
    int w = 0;
    while (*q >= '0' && *q <= '9') { w = w * 10 + (*q - '0'); q++; }
    int d = -1;
    if (*q == '.') { q++; d = 0; while (*q >= '0' && *q <= '9') { d = d * 10 + (*q - '0'); q++; } }
    const char conv = *q;
    // A trailing 'c' marks the DC decimal-comma mode (see
    // fortran_format_to_printf): the field is built with the usual '.' and
    // the separator is swapped at the end, so the width arithmetic and the
    // overflow rule see the same character count either way (',' and '.' are
    // both one byte).
    bool comma = (conv == 'c');
    // w == 0 is a REAL width for the F0.d unlimited field, so it must reach
    // the branch below; for every other conversion it still means "no field".
    if (w < 0 || (w == 0 && (is_int || (conv != 'f' && conv != 'c'))))
        return std::string();
    if (is_int ? (conv != 'd' && conv != 'i')
               : (conv != 'f' && conv != 'c'))
        return std::string();

    char buf[256];
    if (is_int) {
        std::snprintf(buf, sizeof(buf), plus ? "%+lld" : "%lld", ival);
    } else {
        std::snprintf(buf, sizeof(buf), plus ? "%+.*f" : "%.*f",
                      d < 0 ? 6 : d, target_zero_sign(dval));
    }
    std::string s(buf);
    // Iw.m (F2018 13.7.2.1): the field holds AT LEAST m digits, zero-padded
    // when the value's own digit count is smaller, and an m of zero with a
    // value of zero prints BLANKS.  The `m` was parsed into `d` and then
    // dropped, so `I2.2` on 8 printed " 8" where gfortran prints "08"
    // (measured: gap_dg_arrayio_12's `write(cdate(:)(5:6),'(i2.2)')`).
    if (is_int && d >= 0) {
        const bool neg = !s.empty() && (s[0] == '-' || s[0] == '+');
        const size_t digits = s.size() - (neg ? 1 : 0);
        if (d == 0 && ival == 0) {
            s = std::string(neg ? 1 : 0, ' ');
        } else if ((int)digits < d) {
            s = (neg ? s.substr(0, 1) : std::string())
                + std::string(static_cast<size_t>(d) - digits, '0')
                + s.substr(neg ? 1 : 0);
        }
    }
    // Fw.0 keeps the decimal point: printf's %.0f drops it, gfortran prints
    // `3742.`.  Appended here so the width arithmetic and the overflow rule
    // below measure the field the record will actually hold.
    if (!is_int && d == 0) s += '.';
    // DC: swap the separator on the finished digits.  Done here, on the
    // assembled field, rather than by teaching printf a ',': the width
    // arithmetic and the overflow rule below must measure the same string
    // the record will hold, and ',' and '.' are both one byte, so the swap
    // can happen at either end — this keeps it in one place.
    auto sep = [comma](std::string t) {
        if (comma) {
            size_t p = t.find('.');
            if (p != std::string::npos) t[p] = ',';
        }
        return t;
    };
    // F0.d — the unlimited field: the value's own width, never padded and
    // never asterisk-filled.  gfortran drops a leading zero in front of the
    // point when there is a fraction to carry ("0.0" -> ".0", "0." stays
    // "0." because d == 0 leaves nothing after the point), which is the same
    // compact spelling the overflow rule below uses.
    if (w == 0) {
        const size_t dot0 = s.find('.');
        if (dot0 != std::string::npos && _leading_zero_droppable(s, dot0))
            return sep(s.substr(0, dot0 - 1) + s.substr(dot0));
        return sep(s);
    }
    if ((int)s.size() <= w) {
        // Fits: right-justify.  The caller appends the field verbatim.
        return std::string(w - s.size(), ' ') + sep(s);
    }

    // Overflow.  The compact form drops the '0' immediately before the
    // decimal point — only for the "0.xxx"/"-0.xxx" shapes, where that zero
    // carries no information (F7.6 on 0.0 -> ".000000").
    const size_t dot = s.find('.');
    if (dot != std::string::npos && _leading_zero_droppable(s, dot)) {
        std::string c = s.substr(0, dot - 1) + s.substr(dot);
        if ((int)c.size() <= w) return std::string(w - c.size(), ' ') + sep(c);
    }
    return std::string(w, '*');
}
#endif

// Does the edit descriptor a data item is being formatted under apply to a
// value of THAT item's type?
//
// F2018 12.6.2.3 makes an edit descriptor TYPE-SPECIFIC: an integer edit
// descriptor (Iw/Bw/Ow/Zw — all lowered to a printf integer conversion)
// applies to an INTEGER data item, and a real one (Fw.d/Ew.d/Gw.d — lowered
// to a printf floating conversion) to a REAL item.  A data item of an
// incompatible type is an ERROR CONDITION of the I/O statement (12.11.5),
// which is what its ERR= specifier transfers control for — and for a
// CHARACTER item under a numeric conversion it is also the one thing the
// printf conversion below cannot survive: `snprintf(part, sizeof part,
// "%3d", "abc")` formats a POINTER.
//
// ONLY that one shape is reported, because it is the shape BOTH reference
// processors file as an error condition — measured on the harness flags:
//
//   write(s,'(I3)',err=100) 'abc'
//     gfortran 15.2: control transfers to 100, IOSTAT 5006
//     ifort    2021.4: control transfers to 100, IOSTAT 61
//
// The numeric mismatches are NOT: gfortran calls `write(s,'(I3)',err=100)
// 1.5d0` (and an INTEGER under Fw.d) an error too -- 5006, transfer -- but
// ifort reports NO condition at all for the same statements (0, and it
// FORMATS them: a REAL under Iw becomes "***", an INTEGER under Fw.d
// becomes "0.000").  A branch keyed on the gfortran answer would fire where
// the ifort reference does not, so a numeric item keeps its existing
// treatment; this predicate answers false for every one of them.
//
// A numeric item under Aw is not a mismatch either: this runtime formats its
// raw bytes as characters, and both processors write it with no condition
// (`write(s,'(A3)',err=100) 5` -- measured, gfortran and ifort, no transfer).
template<typename T>
inline bool _sprintf_spec_mismatch(const char* spec) {
    using V = std::decay_t<T>;
    // The CHARACTER item types: those with a string arm, or the const char*
    // / char* the final arm accepts (a CHARACTER literal, or a lowered
    // CHARACTER dummy).  Everything else — numbers, LOGICALs (whose Lw arm
    // or the builder's own static_assert decides) — is out of scope here.
    if constexpr (std::is_same_v<V, char> || std::is_same_v<V, const char*> ||
                  std::is_same_v<V, char*> || is_fstring<V>::value ||
                  is_fstring_dyn<V>::value || std::is_same_v<V, std::string>) {
        const size_t n = std::strlen(spec);
        // A printf conversion is what this can be about; the custom Fortran
        // E/D/G/Z markers (\x01...) and the T/TL/TR markers carry none.
        if (n < 2 || spec[0] != '%') return false;
        const char conv = spec[n - 1];
        // The numeric conversions, i.e. exactly those the integer and real
        // edit descriptors are lowered to.  `%s` (A) and `%c` (L) are not
        // among them.
        return conv == 'd' || conv == 'i' || conv == 'u' || conv == 'o' ||
               conv == 'x' || conv == 'X' || conv == 'f' || conv == 'F' ||
               conv == 'e' || conv == 'E' || conv == 'g' || conv == 'G';
    } else {
        return false;
    }
}

template<typename Target>
struct sprintf_builder {
    using _target_t = std::conditional_t<std::is_same_v<Target, fstring_view>,
                                         fstring_view, Target&>;
    _target_t target;
    const char* fmt;
    std::string _owned_fmt;
    char _buf[512];
    size_t _pos;
    bool parsed = false;
    bool is_range = false;            // true → write to substring range
    size_t _range_lo = 1;             // substring start (1-based)
    size_t _range_hi;                 // substring end (1-based, inclusive)
    int nspec = 0;
    int spec_idx = 0;
    // Colon tracking, the same two facts the external builder keeps
    // (write_builder::colon_spec/colon_satisfied): colon_spec is the index of
    // the first spec at or after a ':' and colon_satisfied says an item was
    // actually consumed there.  F2018 13.8.1.4: the colon terminates format
    // control when no further items remain, so the text that follows it is
    // emitted only when an item reaches past it — and the marker itself is
    // never output (it used to be, as a raw 0x05 byte, because this parser
    // treats the group markers as literal text and had no colon case at all).
    int colon_spec = -1;
    bool colon_satisfied = false;
    int colon_trailing_len = 0;
    // Unlimited format item `*(...)` reversion state (F2018 13.4 para 8):
    // mirrors write_builder's fields stored in ParsedFmt.
    bool has_unlimited_group = false;
    int data_spec_start = 0;
    std::string _outer_prefix;
    std::vector<std::string> specs;
    // Literal text before each specifier, and after the last one.  Kept
    // separate from the spec itself (mirroring write_builder::write_one_fmt)
    // so a spec is always a pure printf conversion / \x01 marker — the
    // A-format dispatch checks spec.front()=='%', which a glued literal
    // prefix (e.g. "(" in "(%2s") would defeat and fall back to a
    // NUL-terminated %s read of a non-NUL-terminated fstring.
    std::vector<std::string> spec_prefixes;
    // Per-run colon offsets and the trailing run's own — see ParsedFmt's
    // ``spec_prefix_colons``: a repeated group repeats its colon, so the
    // FIRST colon is not the one that terminates a later iteration.
    std::vector<int> spec_prefix_colons;
    int trailing_colon = -1;
    const std::vector<int>& _prefix_colons() const {
        return _cached_fmt ? _cached_fmt->spec_prefix_colons : spec_prefix_colons;
    }
    // Format-cache hit: reference the immutable cache entry instead of
    // deep-copying the spec vectors per sprintf call (see write_builder).
    const ParsedFmt* _cached_fmt = nullptr;
    const std::vector<std::string>& _specs() const {
        return _cached_fmt ? _cached_fmt->specs : specs;
    }
    const std::vector<std::string>& _prefixes() const {
        return _cached_fmt ? _cached_fmt->spec_prefixes : spec_prefixes;
    }
    std::string trailing;
    // IOSTAT= target of the internal WRITE that built this record, when the
    // statement carried one — see internal_write_iostat for when and with
    // what it is assigned.
    iostat_var iostat_ptr;
    template<typename T>
    sprintf_builder& iostat(T& v) { iostat_ptr.bind(v); return *this; }
    // Did this statement meet an ERROR CONDITION (F2018 12.11.5)?
    //
    // Set by `operator,` when a data item's type does not match its edit
    // descriptor (_sprintf_spec_mismatch), and by the destructor when the
    // formatted record did not fit AND this processor files that overflow as
    // an error (internal_overflow_is_error).  It is what the statement's ERR=
    // specifier transfers control for.
    bool err_met = false;
    // The format itself is MALFORMED, so the statement met an error condition
    // before it edited anything (see fortran_format_to_printf's invalid_out
    // for the rule set).  gfortran then leaves the record untouched and
    // reports 5006; the destructor below does the same.
    bool fmt_invalid = false;
    // Format exhausted with items remaining (no data-edit descriptor at all
    // in the format): also 5006, but the literal text is still emitted.
    bool fmt_exhausted = false;
    // The ERR= branch's flag.  Bound by the generated statement and assigned
    // in the destructor exactly as IOSTAT= is — so the branch reads a flag
    // for the condition the destructor is the first to know (the overflow) as
    // well as for the one the item stream reports.
    bool* err_flag = nullptr;
    sprintf_builder& err_condition(bool& flag) { err_flag = &flag; return *this; }
    // The ARRAY internal file's record did not fit its element: report the
    // END-OF-RECORD condition through the same pair of facts a scalar
    // internal WRITE uses (``internal_write_iostat``), because it IS the same
    // condition — the element is that record's whole extent.  Called by the
    // array builder after distributing the stream, once the text is known.
    void report_record_overflow() {
        if (!iostat_ptr.is_bound() && !err_flag) return;
        internal_write_iostat(iostat_ptr, 1, 0);
        if (internal_overflow_is_error && err_flag) *err_flag = true;
    }
    // The ARRAY internal file ran out of RECORDS (more records than
    // elements): its END-OF-FILE answer, gfortran -1.  An end condition, so
    // ERR= never catches it.
    void report_record_end() {
        if (iostat_ptr.is_bound()) iostat_ptr.assign(iostat_end);
    }
    // ``finish()`` runs at most once (destructor and an explicit caller).
    bool _finished = false;
    // Keep the record-break characters a format ENDS with.  An ARRAY
    // internal file needs them: a trailing '/' starts another record, which
    // the reference processor writes as an empty element (measured:
    // ``write(r,'(i2/)') 1`` leaves r(2) blank).  A scalar internal file
    // cannot grow, so the scalar paths strip them as before.  It also
    // selects the format cache ENTRY, because the parsed text differs.
    bool _keep_trailing = false;
    // See ``set_array_records``: reversion starts a new record on an ARRAY
    // internal file (each element is a record), never on a scalar one.
    bool _array_records = false;
    // Position edit descriptors (Tn/TLn/TRn): pending target column
    // (0-based, -1 = none), resolved lazily before the next emitted char.
    int _tab_col = -1;
    char _tab_op = 'T';
    size_t _max_pos = 0;   // highest _pos reached (overwrite may retreat _pos)
    size_t _rec_start = 0; // offset just past the last record break ('\n')
    // ── Deferred positioning blanks ──
    // libgfortran does not write the blanks an X/TR (or a forward Tn) implies
    // at the moment it meets the descriptor: it accumulates them and discharges
    // them just before the next data-producing descriptor, "to suppress
    // trailing spaces" (transfer.c).  That is observable whenever a Tn follows
    // an X inside text this statement already wrote:
    //     (10("."),t1,a5,1x,a5)    -> "RADIX ZZZZZ"   the X blank lands at 6
    //     (19("."),t1,g0,1x,t21,g0)-> the X blank is DROPPED, the dots stay
    // and the blanks that do survive are the columns between the highest
    // column written so far and the new cursor, never the already-written
    // ones (measured: with 10 columns written and the cursor back at 5,
    // 8X before the next item blanks only columns 11-13).
    size_t _sf_pend_from = 0;   // first column to blank at the next transfer
    size_t _sf_pend_len = 0;    // how many blank columns

    // Discharge the pending blanks into the buffer (called before a literal
    // character or a data item is written).
    void _sf_flush_pending() {
        if (_sf_pend_len == 0) return;
        for (size_t i = 0; i < _sf_pend_len; i++) {
            size_t at = _sf_pend_from + i;
            if (at + 1 >= sizeof(_buf)) break;
            _buf[at] = ' ';
        }
        size_t end = _sf_pend_from + _sf_pend_len;
        if (end > _max_pos) _max_pos = end;
        _sf_pend_from = _sf_pend_len = 0;
    }
    // Record `len` pending blank columns starting at `from`, merging with a
    // run that already ends there (consecutive X/TR descriptors accumulate).
    void _sf_add_pending(size_t from, size_t len) {
        if (len == 0) return;
        if (_sf_pend_len > 0 && from == _sf_pend_from + _sf_pend_len) {
            _sf_pend_len += len;
            return;
        }
        // A gap that starts where the pending run already ends extends it;
        // anything else is a NEW run (a Tn re-derived the gap).
        _sf_pend_from = from;
        _sf_pend_len = len;
    }

    // Terminate the record, and take the opportunity to record the extent.
    // The NUL belongs at the FAR end of what has been written, never at _pos:
    // a backward Tn/TLn retreats _pos into the middle of the record, so a NUL
    // there clobbers a character already written (`write(l,'(1X,A,T1,A)')
    // 'A','B'` lost the 'A' and produced "B\0").  This is the same rule
    // _emit_sf_text follows; the value arms must follow it too.
    void _term() {
        if (_pos > _max_pos) _max_pos = _pos;
        _buf[_max_pos] = '\0';
    }

    // Resolve a pending Tn/TLn/TRn positioning against the current _pos.
    // Internal WRITE builds into the _buf array, so overwrite = rewind _pos
    // and let the next memcpy overwrite the old bytes.
    void _sf_resolve_tab() {
        if (_tab_col < 0) return;
        // Position edit descriptors are relative to the CURRENT RECORD, not
        // to the whole formatted stream.  An ARRAY internal file concatenates
        // every record into this buffer, so a TLn in a later record must not
        // reach back across the '\n' that ended the previous one (measured:
        // '("hello",t1,"HELLO",1x,"!"/"world",tl12,"WORLD")' overwrote the
        // FIRST record's "hello" with "HWORLD").  _rec_start is the offset
        // just past the last record break, so both Tn (absolute column) and
        // TLn (backward) are clamped inside the record they belong to.
        int target = _tab_col;
        char op = _tab_op;
        _tab_col = -1;
        if (target > (int)_pos) {
            // Forward move.  The blanks between the highest column written so
            // far and the target are PENDING (see _sf_pend_len); a relative
            // move that stays inside already-written text keeps its own count,
            // because X/TR always advances the record by that much while an
            // absolute Tn writes nothing there (libgfortran's two branches in
            // transfer.c differ exactly this way).
            if (target >= (int)_max_pos) {
                _sf_add_pending(_max_pos, (size_t)(target - (int)_max_pos));
            } else if (op == 'R') {
                _sf_add_pending(_pos, (size_t)(target - (int)_pos));
            }
            _pos = (size_t)target;
        } else if (target < (int)_pos) {
            if (_pos > _max_pos) _max_pos = _pos;  // keep pre-overwrite extent
            if (target < (int)_rec_start) target = (int)_rec_start;
            _pos = (size_t)target;   // overwrite from here
            // A backward move discharges nothing: the columns it skips back
            // over are already written (or were never going to be).
            _sf_pend_len = 0;
        }
        // no NUL write here: overwrite may target the middle of _buf, and the
        // caller (value/prefix/trailing emitter) terminates _buf itself
    }

    // Emit a literal prefix/trailing run, resolving T/TL/TR markers.
    void _emit_sf_text(const char* text) {
        if (!text) return;
        for (const char* s = text; *s; ) {
            // Group / reversion / colon markers (\x02..\x07) are STRUCTURAL:
            // they tell the external-WRITE path where a format group restarts
            // on a wrapped record and produce no characters of their own
            // (no_data_literal_bytes strips the same set).  This path has no
            // format reversion, so emitting them as text put raw control
            // bytes in the record — measured, `write(o,'(19("."),t1)')` gave
            // "\x02.\x04.\x04..." instead of nineteen dots.
            if (*s >= '\x02' && *s <= '\x07') { s++; continue; }
            if (static_cast<unsigned char>(*s) == 0x08) {
                s++;
                char op = *s++;
                int col = 0;
                while (*s >= '0' && *s <= '9') { col = col * 10 + (*s - '0'); s++; }
                // Explicit terminator — see _FMT_MARK_END.
                if (static_cast<unsigned char>(*s) == 0x09) s++;
                _tab_op = op;
                if (op == 'T') {
                    // Tn is column n OF THIS RECORD (see _sf_resolve_tab).
                    _tab_col = (int)_rec_start + col - 1;
                } else if (op == 'L') {
                    _tab_col = (int)_pos - col;
                    if (_tab_col < (int)_rec_start) _tab_col = (int)_rec_start;
                } else { // 'R'
                    _tab_col = (int)_pos + col;
                }
                continue;
            }
            _sf_resolve_tab();
            // A literal character is a data-producing edit: the pending blanks
            // are discharged before it (transfer.c flushes on FMT_STRING too).
            _sf_flush_pending();
            bool _sf_wrote = false;
            if (_pos + 1 < sizeof(_buf)) { _buf[_pos++] = *s; _sf_wrote = true; }
            if (_pos > _max_pos) _max_pos = _pos;
            if (_sf_wrote && *s == '\n') _rec_start = _pos;
            s++;
        }
        // Terminate at the far end of the buffer.  After a backward Tn/TLn
        // overwrite _pos may sit inside the buffer while _max_pos holds the
        // true end; a NUL at _pos would clobber a meaningful character.
        _buf[_pos > _max_pos ? _pos : _max_pos] = '\0';
    }

    sprintf_builder(_target_t t, const char* f, bool keep_trailing_records = false)
        : target(t), fmt(f), _pos(0), _range_hi(t.capacity()),
          _keep_trailing(keep_trailing_records) { _buf[0] = '\0'; }
    sprintf_builder(_target_t t, std::string&& f, bool keep_trailing_records = false)
        : target(t), fmt(nullptr), _owned_fmt(std::move(f)),
          _pos(0), _range_hi(t.capacity()),
          _keep_trailing(keep_trailing_records) {
        fmt = _owned_fmt.c_str();
        _buf[0] = '\0';
    }

    // The target is an ARRAY internal file, so every element is a RECORD
    // (F2018 12.6.2.2) and format REVERSION therefore begins a new record
    // (12.6.2.3/13.8.1: an exhausted format with items remaining terminates
    // the current record and restarts at the left parenthesis).  A scalar
    // internal file has ONE record, which cannot grow, so reversion there
    // simply continues in place.  Set by ``sprintf_array_builder``.
    void set_array_records() { _array_records = true; }

    sprintf_builder(_target_t t, size_t lo, size_t hi, const char* f)
        : target(t), fmt(f), _pos(0), is_range(true), _range_lo(lo), _range_hi(hi) { _buf[0] = '\0'; }
    sprintf_builder(_target_t t, size_t lo, size_t hi, std::string&& f)
        : target(t), fmt(nullptr), _owned_fmt(std::move(f)),
          _pos(0), is_range(true), _range_lo(lo), _range_hi(hi) {
        fmt = _owned_fmt.c_str();
        _buf[0] = '\0';
    }

    sprintf_builder(const sprintf_builder&) = delete;
    sprintf_builder& operator=(const sprintf_builder&) = delete;

    void parse_format() {
        if (parsed) return;
        parsed = true;
        const int _mode = _keep_trailing ? 2 : 1;
        if ((_cached_fmt = fmt_parse_cache_find(_mode, fmt)) != nullptr) {
            // Cache hit: reference the immutable parsed vectors via
            // _cached_fmt; copy only the scalars + trailing (which the
            // destructor emits / may normalize).
            nspec = _cached_fmt->nspec;
            trailing = _cached_fmt->trailing;
            colon_spec = _cached_fmt->colon_spec;
            colon_trailing_len = _cached_fmt->colon_trailing_len;
            has_unlimited_group = _cached_fmt->has_unlimited_group;
            data_spec_start = _cached_fmt->data_spec_start;
            _outer_prefix = _cached_fmt->_outer_prefix;
            trailing_colon = _cached_fmt->trailing_colon;
            fmt_invalid = _cached_fmt->invalid;
            return;
        }
        ParsedFmt _pf;
        if (fmt_parse_cache_try_get(_mode, fmt, _pf)) {
            specs = std::move(_pf.specs);
            spec_prefixes = std::move(_pf.spec_prefixes);
            spec_prefix_colons = std::move(_pf.spec_prefix_colons);
            nspec = _pf.nspec;
            trailing = std::move(_pf.trailing);
            colon_spec = _pf.colon_spec;
            colon_trailing_len = _pf.colon_trailing_len;
            has_unlimited_group = _pf.has_unlimited_group;
            data_spec_start = _pf.data_spec_start;
            _outer_prefix = std::move(_pf._outer_prefix);
            trailing_colon = _pf.trailing_colon;
            fmt_invalid = _pf.invalid;
            return;
        }
        bool _fmt_invalid = false;
        std::string pf = fortran_format_to_printf(fmt, &has_unlimited_group, &_fmt_invalid);
        // A format with no '/' edit descriptor produces exactly ONE record
        // (F2018 12.6.2.2) — but fortran_format_to_printf always ends its
        // translation with a record break, appending a SYNTHETIC one when
        // the format has none of its own (it appends only when the
        // translation contains no '\n' at all).  Retaining that one would
        // make the array distributor read a second, empty record and blank
        // the element after the record just written (measured:
        // write(ioline,'(i2,i1)') 12, 4 left ioline(2) blank instead of
        // untouched).  Only a REAL '/' keeps its trailing break.
        bool _fmt_has_break = false;
        for (const char* q = fmt; *q && !_fmt_has_break; ) {
            if (*q == '\'' || *q == '"') {
                char _q = *q++;
                while (*q && *q != _q) q++;
                if (*q) q++;
            } else if (*q == '/') {
                _fmt_has_break = true;
            } else {
                q++;
            }
        }
        if (!_keep_trailing || !_fmt_has_break) {
            while (!pf.empty() && (pf.back() == '\n' || pf.back() == '\r'))
                pf.pop_back();
        }
        // Split into individual format specifiers (printf %-specs and
        // custom \x01 E/D/G/Z markers, mirroring write_one_fmt).
        // Preserve literal text before/between specifiers.
        const char* s = pf.c_str();
        // First, collect any literal prefix before the first specifier
        std::string prefix;
        // Where a colon sits in this run (-1: none) — see ParsedFmt's
        // ``spec_prefix_colons``: a repeated group repeats its colon, so
        // every iteration needs its own answer.
        int prefix_colon = -1;
        while (*s && *s != '%' && static_cast<unsigned char>(*s) != 0x01 && static_cast<unsigned char>(*s) != 0x02 && static_cast<unsigned char>(*s) != 0x05) { prefix += *s; s++; }
        while (*s) {
            if (static_cast<unsigned char>(*s) == 0x02) {
                // Top-level repeated / unlimited group start: record reversion
                // point and the outer prefix that precedes the group so an
                // unlimited group's reversion emits `trailing` and restarts
                // inside `*(...)` without repeating the outer prefix.
                s++;
                data_spec_start = nspec;
                _outer_prefix = prefix;
                while (*s && *s != '%' && static_cast<unsigned char>(*s) != 0x01 && static_cast<unsigned char>(*s) != 0x02 && static_cast<unsigned char>(*s) != 0x05) { prefix += *s; s++; }
            } else if (static_cast<unsigned char>(*s) == 0x05) {
                // Colon: no output of its own.  It marks the position at
                // which format control terminates when the I/O list has no
                // more items (see the member docs), so the spec index that
                // follows it is recorded and the byte is dropped from the
                // literal run it would otherwise join.
                s++;
                if (colon_spec < 0) {
                    colon_spec = nspec;
                    colon_trailing_len = (int)prefix.size();
                }
                if (prefix_colon < 0) prefix_colon = (int)prefix.size();
                while (*s && *s != '%' && static_cast<unsigned char>(*s) != 0x01 && static_cast<unsigned char>(*s) != 0x02 && static_cast<unsigned char>(*s) != 0x05) { prefix += *s; s++; }
            } else if (*s == '%') {
                if (*(s + 1) == '%') {
                    // Escaped literal '%' (printf %%): text, not a spec.
                    // Decode to one literal '%' in the prefix.
                    prefix += '%';
                    s += 2;
                    // Collect any literal text after the escaped '%'
                    while (*s && *s != '%' && static_cast<unsigned char>(*s) != 0x01 && static_cast<unsigned char>(*s) != 0x02 && static_cast<unsigned char>(*s) != 0x05) { prefix += *s; s++; }
                } else {
                    const char* start = s;
                    s++;
                    while (*s && !std::isalpha((unsigned char)*s)) s++;
                    if (*s) s++;
                    // Keep the literal prefix separate from the spec so the
                    // spec stays a pure printf conversion (see member docs).
                    spec_prefixes.push_back(prefix);
                    spec_prefix_colons.push_back(prefix_colon);
                    specs.push_back(std::string(start, s - start));
                    nspec++;
                    prefix.clear();
                    prefix_colon = -1;
                    // Collect any literal text after this spec
                    while (*s && *s != '%' && static_cast<unsigned char>(*s) != 0x01 && static_cast<unsigned char>(*s) != 0x02 && static_cast<unsigned char>(*s) != 0x05) { prefix += *s; s++; }
                }
            } else if (static_cast<unsigned char>(*s) == 0x01) {
                // Custom Fortran E/D/G/Z marker: \x01<type><w>.<d>[,<scale>]
                const char* start = s;
                s++; // skip \x01
                (void)*s++; // skip type: E, D, S, N, G, or Z
                // Read width.digits[,scale[,expdigits]] (see the write path's
                // marker scanner: the trailing fields are optional)
                while (*s && (*s == '.' || (*s >= '0' && *s <= '9'))) s++;
                while (*s == ',') {
                    s++;
                    if (*s == '-') s++;
                    while (*s && *s >= '0' && *s <= '9') s++;
                }
                // Keep the literal prefix separate from the marker spec
                // (the marker keeps its \x01 prefix so operator,() can
                // dispatch it to the marker path)
                spec_prefixes.push_back(prefix);
                spec_prefix_colons.push_back(prefix_colon);
                specs.push_back(std::string(start, s - start));
                nspec++;
                prefix.clear();
                prefix_colon = -1;
                // Collect any literal text after this spec
                while (*s && *s != '%' && static_cast<unsigned char>(*s) != 0x01 && static_cast<unsigned char>(*s) != 0x02 && static_cast<unsigned char>(*s) != 0x05) { prefix += *s; s++; }
            } else {
                prefix += *s;
                s++;
            }
        }
        // Trailing literal text after the last specifier must be emitted
        // after the final formatted value (e.g. ('A',I4,'B') → "A%d B").
        // It is attached to the record end (destructor) rather than to the
        // last spec so the spec itself stays a pure printf conversion.
        trailing = prefix;
        trailing_colon = prefix_colon;
        fmt_invalid = _fmt_invalid;
        fmt_parse_cache_store(_mode, fmt, ParsedFmt{
            pf, specs, spec_prefixes, trailing, _outer_prefix, "", nspec,
            -1, 0, -1, colon_spec, data_spec_start, false, colon_trailing_len,
            has_unlimited_group, spec_prefix_colons, trailing_colon,
            _fmt_invalid});
    }

    // ── Format a single value (consumes one specifier) ──
    // An ARRAY-shaped operand (``has_size_and_bracket``: ``size()`` plus
    // ``flat_elem()``) is never ONE value, so it is excluded here and served
    // by the element-walking arms below — otherwise the same call is
    // ambiguous between this primary and the trait-gated arm (measured:
    // gap_dg_deferred_character_19).  Every scalar this arm is for
    // (``fstring``, ``std::string``, arithmetic, ``const char*``, pointers)
    // lacks that pair, so nothing loses a candidate.
    template<typename T,
             std::enable_if_t<!has_size_and_bracket<T>::value, int> = 0>
    sprintf_builder& operator,(const T& val) {
        if (!fmt) return *this;
        // The statement terminated at the item that met the ERROR CONDITION
        // (F2018 12.11.5: control is transferred, so nothing after it — not
        // the remaining items, nor the trailing literal of the destructor —
        // is formatted).
        if (err_met) return *this;
        parse_format();
        // A MALFORMED format is an error condition of the statement, met at
        // its first data item: gfortran reports it, takes ERR=, and leaves
        // the record untouched (measured: `(foo)`, `(I)`, `(3X)` etc. on
        // gfortran 15.2 — see fortran_format_to_printf's invalid_out).
        if (fmt_invalid) { err_met = true; return *this; }
        // No data-edit descriptors (e.g. format "(1X)"): an ITEM has arrived
        // with nothing to edit it with, which is the "format exhausted with
        // items remaining" error condition (gfortran 5006 for
        // `write(s,'(3X)') 42`, 0 for the same format with no items).  The
        // literal text the format does carry is still emitted — that part of
        // gfortran's behaviour is unchanged here.
        if (nspec == 0) { err_met = true; fmt_exhausted = true; return *this; }
        // A COMPLEX item is edited by TWO successive real edit descriptors —
        // real part, then imaginary part (F2018 13.7.5.2.3 with 12.6.4).  The
        // split must happen BEFORE a specifier is taken for this item, or the
        // complex is formatted by ONE descriptor as list-directed text and the
        // next descriptor lands on the following item (measured:
        // gap_dg_read_float_3's `(2F6.2,2E10.3,2E11.4,2E8.1)` over four
        // COMPLEX items).  Mirrors the external-WRITE path's decomposition.
        if constexpr (std::is_same_v<std::decay_t<T>, f2c_c8> ||
                      std::is_same_v<std::decay_t<T>, f2c_c16> ||
                      std::is_same_v<std::decay_t<T>, f2c_c32>) {
            (*this), val.r;
            (*this), val.i;
            return *this;
        }
        char part[128];
        const char* spec = nullptr;
        int used_idx = 0;
        const auto& _spc_sf = _specs();
        bool _reverted = false;
        if (spec_idx < nspec) {
            used_idx = spec_idx;
            spec = _spc_sf[spec_idx].c_str();
            spec_idx++;
        } else if (has_unlimited_group) {
            // F2018 13.4 para 8: when format control hits the end of an
            // unlimited format item `*(...)` with another item remaining, emit
            // the group's trailing text (past any colon) and revert to its
            // leftmost parenthesis on the SAME record.
            if (!trailing.empty()) _emit_sf_text(trailing.c_str());
            const int _restart = (data_spec_start >= 0 && data_spec_start < nspec)
                ? data_spec_start : 0;
            used_idx = _restart;
            spec = _spc_sf[_restart].c_str();
            spec_idx = _restart + 1;
            _reverted = true;
        } else {
            // Format reversion (F2018 13.8.1: the format is exhausted while
            // items remain, so format control returns to the left parenthesis
            // and the record is terminated).  On an ARRAY internal file that
            // termination is real: the next item starts the NEXT ELEMENT
            // (12.6.2.2 — one record per element), so the record break is
            // written here.  A scalar internal file is one record and
            // continues in place.
            if (_array_records && _pos + 1 < sizeof(_buf)) _buf[_pos++] = '\n';
            spec_idx = 0;
            spec = _spc_sf[0].c_str();
            spec_idx = 1;
        }
        // Emit the literal prefix that precedes this specifier.  Prefixes are
        // kept out of the spec itself (see parse_format) so the spec-based
        // dispatch below always sees a pure conversion / marker.
        const auto& _pref_sf = _prefixes();
        if (used_idx < (int)_pref_sf.size() && !_pref_sf[used_idx].empty()) {
            if (_reverted && !_outer_prefix.empty() &&
                _pref_sf[used_idx].rfind(_outer_prefix, 0) == 0) {
                const std::string _intra = _pref_sf[used_idx].substr(_outer_prefix.size());
                if (!_intra.empty()) _emit_sf_text(_intra.c_str());
            } else {
                _emit_sf_text(_pref_sf[used_idx].c_str());
            }
        }
        // This item is editing at or after the colon, so the text that follows
        // the colon is part of the record (see the member docs).  The flag is
        // what the destructor consults before emitting the trailing run.
        if (colon_spec >= 0 && used_idx >= colon_spec) colon_satisfied = true;
        _sf_resolve_tab();   // a Tn in the prefix positions THIS value
        // Discharge the blanks the positioning descriptors left pending: a
        // data-producing edit is what makes them real (see _sf_pend_len).
        _sf_flush_pending();
        // An edit descriptor applies to an item of ITS type only (F2018
        // 12.6.2.3), and an item of the wrong type is an ERROR CONDITION of
        // the statement (12.11.5) — the condition its ERR= binds.  Record it
        // and drop the item rather than let the printf conversion below read
        // a value the item never held.  The literal prefix emitted above
        // stays in the record, as it does in gfortran: `write(s,'("ab",I3)',
        // err=n) 1.5d0` leaves "ab" in it.
        if (_sprintf_spec_mismatch<T>(spec)) {
            err_met = true;
            return *this;
        }
        // Custom Fortran E/D/G/Z marker spec: "\x01<type><w>.<d>[,<scale>]".
        // Dispatch the marker to the shared formatter (same semantics as the
        // external-WRITE path).  The marker is the whole spec — any literal
        // prefix has already been emitted above.
        // `spec` is a const char*, so the marker is compared by CONTENT.
        if (std::strcmp(spec, "\x01!") == 0) {
            // Bad E/D/G: explicit d=0 under a scale factor other than 1
            // (see the external path).  Error condition, nothing written.
            err_met = true;
            fmt_invalid = true;
            return *this;
        }
        const char* marker = std::strchr(spec, '\x01');
        if (marker) {
            std::string s = fortran_marker_to_string(marker, val);
            size_t clen = s.size();
            if (clen > sizeof(_buf) - _pos - 1) clen = sizeof(_buf) - _pos - 1;
            std::memcpy(_buf + _pos, s.c_str(), clen);
            _pos += clen;
            _term();
            return *this;
        }
        // A non-finite real in a numeric edit descriptor is a right-justified
        // character string, not a number — snprintf would print libc's
        // spelling ("inf", and "-nan" for a negative-signed NaN, a sign
        // gfortran never emits).  Fw.d is the one numeric descriptor that
        // reaches this printf path; E/D/G/ES/EN arrive as markers and are
        // handled above, but both read the same rule.  This guard stands
        // BEFORE the dispatch chain rather than as an arm of it: f2c_r8 is an
        // alias for double, so a non-finite real would otherwise take the
        // arithmetic arm below, which reinterprets bytes for A format.
        // Round-26 follow-up, R26-11.
        if constexpr (std::is_floating_point_v<std::decay_t<T>>) {
            if (std::isnan(static_cast<double>(val)) ||
                std::isinf(static_cast<double>(val))) {
                int w = 12;   // F's default field width
                size_t slen = std::strlen(spec);
                if (slen >= 2 && spec[0] == '%') {
                    const char* q = spec + 1;
                    if (*q == '+' || *q == '-' || *q == ' ') q++;
                    int parsed = 0;
                    while (*q >= '0' && *q <= '9') { parsed = parsed * 10 + (*q - '0'); q++; }
                    if (parsed > 0) w = parsed;
                }
                std::string _nf = fortran_nonfinite_text(static_cast<double>(val), w);
                size_t _nfclen = std::min(_nf.size(), sizeof(_buf) - _pos - 1);
                std::memcpy(_buf + _pos, _nf.data(), _nfclen);
                _pos += _nfclen;
                _term();
                return *this;
            }
        }
        // L edit descriptor (%[w]c produced from Lw): the value is a LOGICAL,
        // so the field spells the LETTER, not the character whose code the
        // value happens to be.  Without this arm a bool/f2c_l4 fell through
        // to the arithmetic arm below, whose %c branch prints the value as a
        // character: "\x01" for true and "\x00" for false — and the NUL also
        // truncated the rest of the record.  gfortran right-justifies the
        // letter in the field.  Mirrors the external-WRITE path
        // (write_builder::write_one_fmt), which already did this correctly.
        //
        // Must precede the is_arithmetic_v arm, and must exclude plain
        // ``char`` (whose %c uses below are deliberate: a CHARACTER*1 is a
        // one-byte string, not a LOGICAL).
        if constexpr (std::is_same_v<std::decay_t<T>, bool> ||
                      std::is_same_v<std::decay_t<T>, f2c_l4> ||
                      std::is_same_v<std::decay_t<T>, f2c_l8>) {
            size_t slen = std::strlen(spec);
            if (slen >= 2 && spec[0] == '%' && spec[slen - 1] == 'c') {
                int w = 0;
                for (size_t i = 1; i + 1 < slen; i++) {
                    if (spec[i] >= '0' && spec[i] <= '9') w = w * 10 + (spec[i] - '0');
                }
                if (w < 1) w = 1;
                const char letter = static_cast<bool>(val) ? 'T' : 'F';
                for (int i = 0; i < w - 1; i++) {
                    if (_pos < sizeof(_buf) - 1) _buf[_pos++] = ' ';
                }
                if (_pos < sizeof(_buf) - 1) _buf[_pos++] = letter;
                _term();
                return *this;
            }
        }
            // Aw on a C-string (a CHARACTER literal, or a CHARACTER dummy
            // that lowers to const char*).  Fortran's A edit descriptor is
            // width-based: it writes the LEFTMOST w characters, and only
            // right-justifies when the field is wider than the value.
            //
            // Must precede the raw-byte arm below, which would memcpy the
            // POINTER itself (sizeof(const char*) == 8) and never truncate —
            // that is why A2 on 'ABCDEFGHIJ' printed all ten characters.
            if (spec[0] == '%' && spec[std::strlen(spec) - 1] == 's'
                    && std::strlen(spec) > 1) {
                int w = 0;
                const size_t slen2 = std::strlen(spec);
                for (size_t i = 1; i + 1 < slen2; i++)
                    if (spec[i] >= '0' && spec[i] <= '9') w = w * 10 + (spec[i] - '0');
                const char* cs = nullptr;
                if constexpr (std::is_same_v<std::decay_t<T>, const char*> ||
                              std::is_same_v<std::decay_t<T>, char*>) {
                    cs = val;
                }
                if (cs) {
                    const size_t m = std::strlen(cs);
                    if (w <= 0) w = (int)m;
                    const size_t take = std::min((size_t)w, m);
                    if (w > (int)take)
                        for (int i = (int)take; i < w; i++)
                            if (_pos < sizeof(_buf) - 1) _buf[_pos++] = ' ';
                    if (take && _pos + take < sizeof(_buf)) {
                        std::memcpy(_buf + _pos, cs, take);
                        _pos += take;
                    }
                    _term();
                    return *this;
                }
            }
        // Handle char + %s format: use %c to avoid undefined behavior
        if constexpr (std::is_same_v<std::decay_t<T>, char>) {
            // Direct pointer test (no std::string copy): is spec "%s"-shaped?
            size_t slen = std::strlen(spec);
            if (slen >= 2 && spec[0] == '%' && spec[slen - 1] == 's')
                snprintf(part, sizeof(part), "%c", val);
            else
                snprintf(part, sizeof(part), spec, val);
        } else if constexpr (is_fstring<std::decay_t<T>>::value ||
                             is_fstring_dyn<std::decay_t<T>>::value) {
            // Fortran A format (%Ns) for fstring: right-justified raw byte copy.
            // snprintf %s right-justifies and stops at NUL, which is wrong for
            // Fortran A format (width-based, preserves NUL bytes embedded in the
            // character array).
            //
            // ``is_fstring_dyn`` (a runtime-length CHARACTER — the buffer of a
            // function whose result length is an expression over the caller's
            // actuals, ``f2c::retbuf``) shares this arm: it exposes the same
            // read surface (data()/capacity()), and the external-WRITE builder
            // above already routes both through one branch.  Without it the
            // type reached the final arm and tripped its static_assert — an
            // internal WRITE of a runtime-length CHARACTER result was a BUILD
            // ERROR (``write(s,'(A)') join2(a,b)``).
            size_t slen = std::strlen(spec);
            if (slen >= 2 && spec[0] == '%' && spec[slen - 1] == 's') {
                int w = 0;
                for (size_t i = 1; i + 1 < slen; i++) {
                    if (spec[i] >= '0' && spec[i] <= '9') w = w * 10 + (spec[i] - '0');
                }
                if (w <= 0) w = (int)val.capacity();
                if (w < (int)val.capacity()) {
                    // Fortran Aw with w < len: take the leftmost w characters
                    size_t cpy = std::min((size_t)w, sizeof(_buf) - _pos - 1);
                    std::memcpy(_buf + _pos, val.data(), cpy);
                    _pos += (int)cpy;
                } else {
                    // Right-justify: leading spaces + all characters
                    if (w > (int)val.capacity()) {
                        size_t pad = std::min((size_t)(w - val.capacity()), sizeof(_buf) - _pos - 1);
                        std::memset(_buf + _pos, ' ', pad);
                        _pos += (int)pad;
                    }
                    size_t cpy = std::min(val.capacity(), sizeof(_buf) - _pos - 1);
                    std::memcpy(_buf + _pos, val.data(), cpy);
                    _pos += (int)cpy;
                }
                _term();
                return *this;
            }
            // Non-A format for fstring: fall through to snprintf
            snprintf(part, sizeof(part), spec, val.data());
        } else if constexpr (std::is_same_v<std::decay_t<T>, std::string>) {
            // A format (%Ns) for std::string — what TRIM returns, and what an
            // internal WRITE such as NASTRAN-95's
            // ``write (sdsn(ids), '(A,".sof",I1)') trim(basename), ids``
            // passes as its first value.
            //
            // Without this arm the value reached the FINAL snprintf as a
            // std::string where ``%s`` wants ``const char*``, so the field
            // printed a garbage pointer instead of the string: the SOF files
            // were named "<junk>.sof1", unit 90's file did not exist, and the
            // subsequent direct READ failed OOB (IOSTAT 5002,
            // "ERROR ENCOUNTERED IN DSREAD, UNIT= 90").  Mirrors the
            // fstring<N> arm above: Fortran's A is width-based, leftmost w
            // characters, right-justified in spaces only when the field is
            // wider than the value.
            size_t slen = std::strlen(spec);
            if (slen >= 2 && spec[0] == '%' && spec[slen - 1] == 's') {
                int w = 0;
                for (size_t i = 1; i + 1 < slen; i++)
                    if (spec[i] >= '0' && spec[i] <= '9') w = w * 10 + (spec[i] - '0');
                if (w <= 0) w = (int)val.size();
                if (w < (int)val.size()) {
                    size_t cpy = std::min((size_t)w, sizeof(_buf) - _pos - 1);
                    std::memcpy(_buf + _pos, val.data(), cpy);
                    _pos += (int)cpy;
                } else {
                    if (w > (int)val.size()) {
                        size_t pad = std::min((size_t)(w - val.size()),
                                              sizeof(_buf) - _pos - 1);
                        std::memset(_buf + _pos, ' ', pad);
                        _pos += (int)pad;
                    }
                    size_t cpy = std::min(val.size(), sizeof(_buf) - _pos - 1);
                    std::memcpy(_buf + _pos, val.data(), cpy);
                    _pos += (int)cpy;
                }
                _term();
                return *this;
            }
            // Non-A format for std::string: %s wants a C string
            snprintf(part, sizeof(part), spec, val.c_str());
        } else if constexpr (std::is_same_v<std::decay_t<T>, f2c_l4> ||
                             std::is_same_v<std::decay_t<T>, f2c_l8>) {
            // A LOGICAL value under a NON-L edit descriptor.  The L arm above
            // returns for ``%Nc``, but every other descriptor still has to
            // name this type or the whole chain discards to the pointer
            // guard below — and ``if constexpr`` instantiates the chain's
            // final ``else`` for a type the earlier statements RETURN for at
            // run time, so an internal WRITE of ``ANY(m, DIM)`` (an array of
            // LOGICAL) hit that guard even though its format is ``(3L1)``
            // (measured: gap_dg_anyallcount_1).  The value is the LOGICAL's
            // stored integer, which is what a numeric field of a LOGICAL
            // asks for.
            {
                const bool _is_int = true;
                std::string _fld = _fmt_numeric_field(
                    spec, _is_int, static_cast<long long>(val.val), 0.0);
                if (!_fld.empty()) {
                    size_t cpy = std::min(_fld.size(), sizeof(_buf) - _pos - 1);
                    std::memcpy(_buf + _pos, _fld.data(), cpy);
                    _pos += cpy;
                    _term();
                    return *this;
                }
            }
            snprintf(part, sizeof(part), spec,
                     static_cast<long long>(val.val));
        } else if constexpr (std::is_same_v<std::decay_t<T>, f2c_c8> ||
                             std::is_same_v<std::decay_t<T>, f2c_c16> ||
                             std::is_same_v<std::decay_t<T>, f2c_c32>) {
            // A COMPLEX never reaches this chain: it is decomposed into its
            // two components BEFORE a specifier is taken for it (see the top
            // of this operator).  The arm is here only because `if constexpr`
            // instantiates the chain's final `else` for the type anyway — the
            // same reason the LOGICAL arm below is spelled out.
        } else if constexpr (std::is_arithmetic_v<std::decay_t<T>>) {
            // Fortran Fw.d / Iw field overflow, BEFORE the generic snprintf
            // (see _fmt_numeric_field).  An empty result means the spec is
            // not a numeric field this handles, so fall through as before.
            {
                const bool _is_int = std::is_integral_v<std::decay_t<T>>;
                std::string _fld = _fmt_numeric_field(
                    spec, _is_int,
                    _is_int ? static_cast<long long>(val) : 0,
                    _is_int ? 0.0 : static_cast<double>(val));
                if (!_fld.empty()) {
                    size_t cpy = std::min(_fld.size(), sizeof(_buf) - _pos - 1);
                    std::memcpy(_buf + _pos, _fld.data(), cpy);
                    _pos += cpy;
                    _term();
                    return *this;
                }
            }
            // A format (%Ns) for non-string types: reinterpret bytes as chars
            // (Fortran A format treats raw bytes of numeric values as characters)
            size_t slen = std::strlen(spec);
            if (slen >= 2 && spec[0] == '%' && spec[slen - 1] == 's') {
                int w = 0;
                for (size_t i = 1; i + 1 < slen; i++) {
                    if (spec[i] >= '0' && spec[i] <= '9') w = w * 10 + (spec[i] - '0');
                }
                if (w <= 0) w = (int)sizeof(T);
                // Fortran A format: when the format width is smaller than the
                // variable's storage size, the first w bytes (lowest address)
                // of the value are written as characters (no type narrowing).
                // On little-endian x86_64, the first bytes are the least
                // significant bytes (mantissa low bytes for floating point).
                // This is what ifort does; do NOT narrow to a smaller type.
                // Directly append to _buf (with width w) since the raw bytes may
                // contain NUL chars that would truncate strlen(part).
                {
                    char raw[sizeof(T)];
                    std::memcpy(raw, &val, sizeof(T));
                    size_t cpy = std::min((size_t)w, sizeof(T));
                    if (cpy > sizeof(_buf) - _pos - 1) cpy = sizeof(_buf) - _pos - 1;
                    std::memcpy(_buf + _pos, raw, cpy);
                    _pos += cpy;
                    if (w > (int)sizeof(T)) {
                        size_t pad = std::min((size_t)(w - (int)sizeof(T)), sizeof(_buf) - _pos - 1);
                        std::memset(_buf + _pos, ' ', pad);
                        _pos += pad;
                    }
                    _term();
                    return *this;
                }
            } else {
                // Arithmetic value, but the spec is NOT A-shaped (`%d` on an
                // INTEGER, `%g` on a REAL): `snprintf` is exactly right, and
                // no pointer can reach here because T is arithmetic.
                snprintf(part, sizeof(part), spec, val);
            }
        } else if constexpr (is_common_ref<std::decay_t<T>>::value) {
            // A COMMON-block member.  `common_ref<T>` is not T — it holds a
            // pointer and converts through `operator T&()`, which a varargs
            // call CANNOT use, so `snprintf(spec, ref)` would print the
            // POINTER.  That was a live defect in NASTRAN's `mis/strscn.cpp`
            // (`f2c::sprintf(chead, 69, 100, "('EXCLUDING TO ',2(F8.1))"),
            // amin, amax`, with amin/amax bound to COMMON REALs), found by
            // the assert below rather than by a wrong number in a report.
            //
            // Re-enter the dispatch with the referenced value, so this arm
            // carries no formatting logic of its own and cannot drift from
            // the arms it lands on.  The explicit `value_type` cast — NOT
            // `*val` — because `common_ref` has no `operator*`; it converts
            // through `operator const T&()`.
            using _cr_t = std::decay_t<T>;
            return operator,(static_cast<const typename _cr_t::value_type&>(val));
        } else {
            // A type with NO arm at all.  `spec` may be A-shaped, in which
            // case `snprintf` would hand it the POINTER and print its
            // address — that is exactly how the SOF filename defect worked:
            // `std::string` had no arm, fell through to here, and the pointer
            // text became the name passed to `OPEN`.  A missing arm must be a
            // BUILD ERROR, not a silent wrong answer.
            //
            // `const char*` is the one legitimate arrival (a CHARACTER
            // literal, or a lowered CHARACTER dummy); an enum is harmless
            // because `snprintf` promotes it to an integer.  Anything else
            // means this dispatch is missing an arm.
            static_assert(std::is_same_v<std::decay_t<T>, const char*> ||
                          std::is_same_v<std::decay_t<T>, char*> ||
                          std::is_enum_v<std::decay_t<T>>,
                          "f2c::sprintf_builder: no arm for this type.  An "
                          "internal-file WRITE of it would print the POINTER "
                          "instead of the value.  Add an `else if constexpr` "
                          "arm beside the fstring / std::string / arithmetic "
                          "ones.");
            snprintf(part, sizeof(part), spec, val);
        }
        // Append to buffer
        size_t clen = strlen(part);
        if (clen > sizeof(_buf) - _pos - 1)
            clen = sizeof(_buf) - _pos - 1;
        memcpy(_buf + _pos, part, clen);
        _pos += clen;
        _term();
        return *this;
    }

    // ── C-string literal: treat as a single value (A format / %s) ──
    // Must shadow the generic array overload, otherwise a string literal
    // would be expanded character-by-character (one spec per char).
    template<size_t M>
    sprintf_builder& operator,(const char (&val)[M]) {
        (*this), static_cast<const char*>(val);
        return *this;
    }

    // ── Array write (Fortran DIMENSION) ──
    template<typename T, size_t M>
    sprintf_builder& operator,(const T (&arr)[M]) {
        for (size_t _i = 0; _i < M; ++_i) {
            (*this), arr.flat_elem(_i);
        }
        return *this;
    }

    // ── operator, for std::vector (allocatable arrays) ──
    template<typename T>
    sprintf_builder& operator,(const std::vector<T>& vec) {
        for (size_t _i = 0; _i < vec.size(); ++_i) {
            (*this), vec[_i];
        }
        return *this;
    }

    // ── operator, for f2c::arr (unified array type) ──
    template<typename T, int D>
    sprintf_builder& operator,(const f2c::arr<T, D>& arr) {
        for (int _i = 0; _i < arr.capacity(); ++_i) {
            (*this), arr.flat_elem(_i);
        }
        return *this;
    }

    // ── operator, for a native-Fortran DESCRIPTOR ──
    // A module deferred-shape array, or an assumed-shape dummy, is bound as
    // the compiler's own descriptor (``fortran_array``) rather than as
    // ``f2c::arr``, so it has neither ``capacity()`` nor ``flat_elem`` and
    // none of the arms above can see it.  Without this arm an internal
    // WRITE of one reached the pointer guard as a type with no arm at all
    // (measured: gap_dg_arrayio_12).  Its element walk is the descriptor's
    // own: ``size()`` elements, addressed 1..n through ``operator()`` — the
    // same pair ``as_logical`` above reads.
    template<typename T, int D>
    sprintf_builder& operator,(const f2c::fortran_array<T, D>& arr) {
        const ptrdiff_t n = arr.size();
        for (ptrdiff_t _i = 1; _i <= n; ++_i) {
            (*this), arr(_i);
        }
        return *this;
    }

    // ── operator, for any OTHER array SHAPE ──
    // A section of a native-Fortran descriptor
    // (``fortran_array<T,D>::slice_view``) is a view with the same
    // ``size()``/``flat_elem()`` contract ``f2c::arr`` and its proxies carry,
    // yet it is none of the concrete types the arms above name.  Without this
    // arm an internal WRITE of a SECTION reached the pointer guard as a type
    // with no arm at all (measured: gap_dg_deferred_character_19's
    // ``write(buffer,'(3A5)') ca(1:3)``).  The trait is the runtime's one
    // statement of "this operand is array-shaped and element-addressable";
    // the concrete containers keep their own arms above, so they are
    // excluded here and no call is ambiguous.
    template<typename T,
             std::enable_if_t<has_size_and_bracket<T>::value
                              && !_is_arr_type<std::decay_t<T>>::value,
                              int> = 0>
    sprintf_builder& operator,(const T& arr) {
        const int n = static_cast<int>(arr.size());
        for (int _i = 0; _i < n; ++_i) {
            // A CHARACTER array whose LEN is a RUNTIME value carries the
            // zero-width marker ``fstring<0>`` as its element type, so the
            // view ``flat_elem`` hands back answers ``len() == 0`` for every
            // element even though the storage and the descriptor are correct.
            // The edit descriptor then emits a zero-width field (``A5`` wrote
            // five blanks), and the whole WRITE produced nothing: measured on
            // gap_dg_deferred_character_19's ``write(buffer,'(3A5)') ca(1:3)``,
            // whose buffer came out twenty blanks.
            //
            // The WIDTH such a container states is ``elem_len_bytes()`` — the
            // descriptor's own recorded span, the same accessor
            // ``f2c_ptr_array.h`` reads for exactly this reason.  Where it
            // exists it is authoritative over the type parameter; where it
            // does not (every fixed-width container) the element is emitted
            // as-is, so this arm changes nothing for them.
            (*this), _io_list_elem(arr, _i);
        }
        return *this;
    }

    // ── operator, for f2c::fixed_arr (inline-storage SAVE-local array) ──
    template<typename T, int D>
    sprintf_builder& operator,(const f2c::fixed_arr<T, D>& arr) {
        for (int _i = 0; _i < arr.capacity(); ++_i) {
            (*this), arr.flat_elem(_i);
        }
        return *this;
    }

    // ── operator, for f2c::ptr_array (F90 POINTER arrays) ──
    template<typename T, int Rank>
    sprintf_builder& operator,(const f2c::ptr_array<T, Rank>& parr) {
        for (size_t _i = 0; _i < parr.size(); ++_i) {
            (*this), parr.flat_elem(_i);
        }
        return *this;
    }

    // ── operator, for f2c::scalar_ptr (F90 scalar POINTER) ──
    // Auto-dereference to the underlying value for write.
    template<typename T>
    sprintf_builder& operator,(const f2c::scalar_ptr<T>& ptr) {
        const T& val = *static_cast<const T*>(ptr.data());
        (*this), val;
        return *this;
    }

    // ── A GROUP of part references over one array ──
    // The internal-file twin of write_builder's overload: an array of a
    // derived type contributes each ELEMENT's components, in element order
    // (F2018 12.6.4.8).  See ``part_ref_rows`` in part_ref.h.
    template<typename Base, typename... Accs>
    sprintf_builder& operator,(const f2c::part_ref_rows<Base, Accs...>& rows) {
        rows.for_each([this](const auto& val) {
            (*this), val;
        });
        return *this;
    }

    // ── Implied-DO ──
    template<typename Func, typename R>
    sprintf_builder& operator,(const implied_do<Func, R>& ido) {
        ido.for_each([this](const auto& val) {
            (*this), val;
        });
        return *this;
    }

    // ── Implied-DO ref (for (i,i=1,N): uses external var) ──
    template<typename T>
    sprintf_builder& operator,(const implied_do_ref<T>& ido) {
        ido.for_each([this](const auto& val) {
            (*this), val;
        });
        return *this;
    }

    // ── Destructor: emit trailing literal, copy to target ──
    //
    // The record-producing half is ``finish()`` so a caller that needs the
    // formatted text BEFORE the builder's lifetime ends can ask for it once:
    // an ARRAY internal file writes the same formatted stream as several
    // RECORDS (one per array element, see ``sprintf_array_builder``), and it
    // must read the text after every item has been streamed but before this
    // object is destroyed.  Destructor and ``finish()`` share one body, so
    // they cannot disagree about what the record is.
    void finish() {
        if (_finished) return;
        _finished = true;
        // A format with NO data-edit descriptor at all — `write(s,'("ab")')`,
        // whose entire text is literal — still produces that text as the
        // record, even when the statement has no output item (F2018 12.11:
        // the internal file's record IS the formatted output).  So the format
        // must be parsed here: parse_format() is otherwise reached only from
        // `operator,` (i.e. only when there IS an item), and `trailing` —
        // which holds the WHOLE text in that case — stayed empty, leaving the
        // record blank.
        if (fmt) parse_format();
        // A MALFORMED format: gfortran reports the error condition and leaves
        // the internal file untouched (measured: `(foo)`, `(I)`, `(F8)`,
        // `(G15.0)`, `(0X,I5)` … leave the target byte-identical and set
        // IOSTAT 5006 / take ERR=).  Nothing is formatted, so nothing is
        // written — including the trailing literal run below.
        if (fmt_invalid) {
            bad_format_iostat(iostat_ptr);
            err_met = true;
            if (err_flag) *err_flag = true;
            return;
        }
        // Trailing literal after the last data-edit descriptor (e.g. ")" in
        // ('A',I4,')') is emitted once at record end.  It must not be glued
        // to the last spec (that would break the spec dispatch), so it is
        // appended here after all values have been formatted.  A statement
        // that met an ERROR CONDITION (see err_met) terminated before this
        // point, so its trailing text is not emitted either.
        // The colon (F2018 13.8.1.4): when the I/O list ends at or before the
        // colon, format control terminates there, so the literal run that
        // follows it is not part of the record.  Text between the colon and
        // the next spec is that spec's prefix and is therefore already absent
        // whenever the spec was never reached; what this has to suppress is
        // the after-the-last-spec run, which is exactly `trailing`.
        if (!err_met) {
            const auto& _pref_fin = _prefixes();
            if (spec_idx < nspec) {
                // The I/O list ended before the format did: format control
                // continues through non-data edit descriptors and stops at
                // the next DATA edit descriptor (F2018 13.8.1), so only the
                // literal run up to that descriptor belongs to the record
                // (measured: write(s,'(i2,"x",i2)') 1 → " 1x", while the
                // run after the next descriptor is absent).  For an ARRAY
                // internal file this run also carries the record breaks that
                // follow the last value ('(3(2x,i4/)/3(3x,i6/))' with three
                // items leaves empty records after them).
                if (spec_idx < (int)_pref_fin.size() && !_pref_fin[spec_idx].empty()) {
                    // The run at this spec may BEGIN with a colon edit
                    // descriptor: the I/O list is exhausted exactly there, so
                    // only what precedes the colon belongs to the record
                    // (F2018 13.8.1.4).  Per-run, so a REPEATED group's colon
                    // terminates every iteration, not only the first
                    // (gap_dg_substr_4).
                    const auto& _pcols = _prefix_colons();
                    const int _pcol = spec_idx < (int)_pcols.size()
                        ? _pcols[spec_idx] : -1;
                    if (_pcol >= 0)
                        _emit_sf_text(_pref_fin[spec_idx].substr(0, (size_t)_pcol).c_str());
                    else if (colon_spec >= 0 && !colon_satisfied && spec_idx >= colon_spec)
                        _emit_sf_text(_pref_fin[spec_idx].substr(0, (size_t)colon_trailing_len).c_str());
                    else
                        _emit_sf_text(_pref_fin[spec_idx].c_str());
                }
            } else if (!trailing.empty()) {
                // The colon (F2018 13.8.1.4): when the I/O list ends at or before
                // the colon, format control terminates there, so only the part of
                // the trailing run that precedes it belongs to the record.  Text
                // between the colon and the next spec is that spec's prefix and is
                // already absent whenever the spec was never reached.
                if (trailing_colon >= 0)
                    _emit_sf_text(trailing.substr(0, (size_t)trailing_colon).c_str());
                else if (colon_spec >= 0 && !colon_satisfied)
                    _emit_sf_text(trailing.substr(0, (size_t)colon_trailing_len).c_str());
                else
                    _emit_sf_text(trailing.c_str());
            }
        }
        // Extent of the formatted record: after a backward Tn/TLn overwrite
        // _pos may sit inside the buffer while _max_pos holds the true end.
        const size_t extent = _pos > _max_pos ? _pos : _max_pos;
        bool overflow = false;
        if (is_range) {
            // Substring mode: only overwrite target[_range_lo.._range_hi].
            // For owning strings, clamp the record to target.capacity(), as
            // their write_substr does.  For non-owning fstring_view, keep the
            // explicit bounds (legacy sequence-associated buffers may be
            // larger than the hidden element length).
            size_t rlo = _range_lo < 1 ? 1 : _range_lo;
            size_t rhi = _range_hi;
            if constexpr (!std::is_same_v<std::decay_t<Target>, fstring_view>) {
                if (rhi > target.capacity()) rhi = target.capacity();
            }
            overflow = internal_write_iostat(iostat_ptr, extent,
                                             rhi >= rlo ? rhi - rlo + 1 : 0);
            target.write_substr(_range_lo, _range_hi, _buf, extent);
        } else {
            // Whole-variable mode: space-pad then copy formatted content
            overflow = internal_write_iostat(iostat_ptr, extent, target.capacity());
            std::memset(target.data(), ' ', target.capacity());
            size_t copy = extent;
            if (copy > target.capacity()) copy = target.capacity();
            std::memcpy(target.data(), _buf, copy);
        }
        // A record that did not fit is an END-OF-RECORD condition, which ERR=
        // does not catch — except where this processor files it as an error
        // instead (see internal_overflow_is_error), in which case the ERR=
        // branch must fire for it.
        if (overflow && internal_overflow_is_error) err_met = true;
        // A format exhausted with items remaining outranks the extent report:
        // it is the condition gfortran answers 5006 for (see fmt_exhausted).
        if (fmt_exhausted) bad_format_iostat(iostat_ptr);
        if (err_flag) *err_flag = err_met;
    }

    ~sprintf_builder() { finish(); }

    // The formatted text, valid once ``finish()`` has run.  ``_max_pos`` is
    // the FAR end of what was written (a backward Tn/TLn may leave ``_pos``
    // inside the record), which is the record's extent here as well.
    const char* text() const { return _buf; }
    size_t text_size() const { return _pos > _max_pos ? _pos : _max_pos; }
};

template<typename Target,
         std::enable_if_t<!std::is_same_v<std::decay_t<Target>, fstring_view>, int> = 0>
inline sprintf_builder<Target> sprintf(Target& target, const char* fmt) {
    return sprintf_builder<Target>(target, fmt);
}
inline sprintf_builder<fstring_view> sprintf(fstring_view target, const char* fmt) {
    return sprintf_builder<fstring_view>(target, fmt);
}

// ── An assumed-length CHARACTER format operand ──
// Fortran:  CHARACTER(LEN=*),INTENT(IN) :: fmt ;  WRITE (str, fmt) val
// Such a dummy binds as ``f2c::fstring_view``, and the view is the one
// CHARACTER representation the ``const char*`` overloads cannot serve: it is
// a non-owning window with NO NUL after its declared length, and it does not
// convert implicitly (``fstring<N>`` / ``fstring_dyn`` / ``fortran_char`` all
// do; the view must not, or every comparison and concatenation routed through
// a pointer would silently truncate).  So the call is a hard error rather than
// a mis-compile — overload resolution never invents an argument conversion —
// and the whole statement goes with it (016-json-fortran
// ``json_string_utilities.F90``: ``write(str,fmt=int_fmt,iostat=istat) ival``).
//
// Fortran takes the operand's VALUE: the dummy's declared length IS the
// format text (trailing blanks included — the format processor ignores them),
// so the character range is the view's, never a NUL check on the same buffer.
template<typename Target, typename Fmt,
         std::enable_if_t<!std::is_same_v<std::decay_t<Target>, fstring_view>
                          && _is_scalar_char_fmt_v<Fmt>, int> = 0>
inline sprintf_builder<Target> sprintf(Target& target, const Fmt& fmt) {
    return sprintf_builder<Target>(target, _materialize_char_fmt(fmt));
}
template<typename Fmt,
         std::enable_if_t<_is_scalar_char_fmt_v<Fmt>, int> = 0>
inline sprintf_builder<fstring_view> sprintf(fstring_view target, const Fmt& fmt) {
    return sprintf_builder<fstring_view>(target, _materialize_char_fmt(fmt));
}

// Substring range sprintf: f2c::sprintf(buf, lo, hi, "(i3)"), val;
// Overwrites only target[lo..hi] (1-based, inclusive), preserving
// characters outside the range.
template<typename Target,
         std::enable_if_t<!std::is_same_v<std::decay_t<Target>, fstring_view>, int> = 0>
inline sprintf_builder<Target> sprintf(Target& target, size_t lo, size_t hi, const char* fmt) {
    return sprintf_builder<Target>(target, lo, hi, fmt);
}
inline sprintf_builder<fstring_view> sprintf(fstring_view target, size_t lo, size_t hi, const char* fmt) {
    return sprintf_builder<fstring_view>(target, lo, hi, fmt);
}

// The range form of the same operand (WRITE (str(lo:hi), fmt) val): the range
// bounds the TARGET, the format operand's declared length bounds the format.
template<typename Target, typename Fmt,
         std::enable_if_t<!std::is_same_v<std::decay_t<Target>, fstring_view>
                          && _is_scalar_char_fmt_v<Fmt>, int> = 0>
inline sprintf_builder<Target> sprintf(Target& target, size_t lo, size_t hi,
                                       const Fmt& fmt) {
    return sprintf_builder<Target>(target, lo, hi, _materialize_char_fmt(fmt));
}
template<typename Fmt,
         std::enable_if_t<_is_scalar_char_fmt_v<Fmt>, int> = 0>
inline sprintf_builder<fstring_view> sprintf(fstring_view target, size_t lo, size_t hi,
                                             const Fmt& fmt) {
    return sprintf_builder<fstring_view>(target, lo, hi, _materialize_char_fmt(fmt));
}

// ── A CHARACTER ARRAY as the format operand ──
// Fortran lets the format specification be a CHARACTER ARRAY
// (F2018 R1304: ``fmt`` is a character expression, and an array of
// characters is one by 10.1.2.3): ``CHARACTER(LEN=2) :: f(9) = [...]`` then
// ``WRITE (line, f)``.  Its elements are concatenated IN ARRAY ELEMENT ORDER,
// each at its declared length, and the trailing blanks the last element's
// padding adds are ignored by the format processor — exactly the rule the
// external-WRITE overload above states, and it is stated there ONCE for the
// same reason: what makes an operand a format is its ELEMENT type, never the
// container.
//
// The operand is walked through ``array_operand_count``/``array_operand_at``
// (array_intrinsics_v2.h), the runtime's ONE statement of "this is an array
// value" and of which element an index names — so a container, a native
// DESCRIPTOR and a section all take this one path.  Naming the containers
// instead (``capacity()`` + ``operator()``) left an assumed-shape dummy with
// no candidate: a ``fortran_array`` has no ``capacity()`` and its element
// accessor is ``flat_elem`` (measured: gap_dg_pr39865's ``WRITE (b, a)``
// with ``CHARACTER(LEN=1) :: a(9)`` as a dummy — the array was taken for a
// scalar and the format came out empty).
//
// Without this the internal WRITE passed the array itself to the
// ``const char*`` form, which does not convert
// (measured: gap_dg_parameter_array_format).
//
// The concatenated text is held in ``static thread_local`` storage for the
// same reason the external overload uses it: the builder keeps a
// ``const char*`` for its whole lifetime, so the string must outlive the
// statement's temporary builder.
template<typename A, typename = void>
struct _fmt_array_elem { using type = void; };
template<typename A>
struct _fmt_array_elem<
    A, std::enable_if_t<is_f2c_array_v<A> && _f2c_traits_has_flat_elem<A>::value>> {
    using type = std::decay_t<decltype(
        array_operand_at(std::declval<const A&>(), 0))>;
};

template<typename FmtArr,
         typename E = typename _fmt_array_elem<FmtArr>::type,
         std::enable_if_t<(is_fstring<E>::value || is_fstring_dyn<E>::value), int> = 0>
inline const char* _array_fmt_text(const FmtArr& fmt_arr) {
    static thread_local std::string _fmt_buf;
    _fmt_buf.clear();
    const int cap = static_cast<int>(array_traits<std::decay_t<FmtArr>>::size(fmt_arr));
    for (int ai = 0; ai < cap; ++ai) {
        const E& el = array_operand_at(fmt_arr, ai);
        _fmt_buf.append(el.data(), el.capacity());
    }
    while (!_fmt_buf.empty() && _fmt_buf.back() == ' ') _fmt_buf.pop_back();
    return _fmt_buf.c_str();
}

template<typename Target, typename FmtArr,
         typename E = typename _fmt_array_elem<FmtArr>::type,
         std::enable_if_t<!std::is_same_v<std::decay_t<Target>, fstring_view>
                          && (is_fstring<E>::value || is_fstring_dyn<E>::value), int> = 0>
inline sprintf_builder<Target> sprintf(Target& target, const FmtArr& fmt_arr) {
    return sprintf_builder<Target>(target, _array_fmt_text(fmt_arr));
}
template<typename FmtArr,
         typename E = typename _fmt_array_elem<FmtArr>::type,
         std::enable_if_t<(is_fstring<E>::value || is_fstring_dyn<E>::value), int> = 0>
inline sprintf_builder<fstring_view> sprintf(fstring_view target, const FmtArr& fmt_arr) {
    return sprintf_builder<fstring_view>(target, _array_fmt_text(fmt_arr));
}

// The ranged form of the same operand: ``WRITE (str(lo:hi), fmt_arr) val``.
template<typename Target, typename FmtArr,
         typename E = typename _fmt_array_elem<FmtArr>::type,
         std::enable_if_t<!std::is_same_v<std::decay_t<Target>, fstring_view>
                          && (is_fstring<E>::value || is_fstring_dyn<E>::value), int> = 0>
inline sprintf_builder<Target> sprintf(Target& target, size_t lo, size_t hi,
                                       const FmtArr& fmt_arr) {
    return sprintf_builder<Target>(target, lo, hi, _array_fmt_text(fmt_arr));
}
template<typename FmtArr,
         typename E = typename _fmt_array_elem<FmtArr>::type,
         std::enable_if_t<(is_fstring<E>::value || is_fstring_dyn<E>::value), int> = 0>
inline sprintf_builder<fstring_view> sprintf(fstring_view target, size_t lo, size_t hi,
                                             const FmtArr& fmt_arr) {
    return sprintf_builder<fstring_view>(target, lo, hi, _array_fmt_text(fmt_arr));
}

// ── Array internal file, formatted ────────────────────────────────
//
// Fortran:  CHARACTER(LEN=n) :: r(4,2)
//           WRITE (r, '(I5)') 1, 2, 3     ! 11.2.2: records ARE elements
//
// An internal file that is a CHARACTER ARRAY is a file whose RECORDS are its
// elements, in array element order (F2018 12.6.2.2).  A formatted WRITE
// re-starts format control at each record boundary, so one statement can
// fill several elements; the record breaks are already present in the
// formatted text as newlines (``fortran_format_to_printf`` turns each '/' and
// each reversion boundary into one), which is why the whole statement can be
// formatted exactly as before and then SPLIT here, at the one place that
// knows the destination is an array.
//
// ``sprintf_sink`` is a plain in-memory target for the ordinary builder (it
// only has to accept one record's worth of text — the buffer keep the
// complete formatted stream); ``sprintf_array_builder`` is the statement
// object the generated code streams items into and whose destructor
// distributes the records.
struct sprintf_sink {
    char _buf[4096];
    char* data() { return _buf; }
    size_t capacity() const { return sizeof(_buf); }
    void write_substr(size_t, size_t, const char*, size_t) {}
};

// Distribute a formatted record stream across a CHARACTER array target: one
// record per element, in element order; a record that does not fit is
// truncated to the element's length (the element IS the record, so it cannot
// grow — F2018 12.6.2.2); records past the last element are discarded.  An
// element's unwritten trailing part is blank-filled, the same padding a
// whole-variable internal WRITE applies.  Shared by the formatted and the
// list-directed array builders so the two cannot disagree.
//
// Returns TRUE when some record did not fit — the same END-OF-RECORD
// condition a scalar internal WRITE reports through
// ``internal_write_iostat`` (an element is that record's whole extent).  The
// caller reports it; truncation alone leaves the statement looking clean,
// which is what `ierr` observed: gap_dg_arrayio_3 writes a format whose
// record is wider than its 12-character element and gfortran answers -2.
template<typename Target>
inline int _sprintf_array_distribute(Target& target, const char* p, size_t n) {
    const int nrec = static_cast<int>(target.size());
    int rec = 0;
    bool overflow = false;
    bool past_end = false;
    size_t start = 0;
    for (size_t i = 0; i <= n; ++i) {
        if (i < n && p[i] != '\n') continue;
        if (rec >= nrec) { past_end = true; break; }
        auto&& el = target.flat_elem(rec);
        const size_t cap = el.capacity();
        std::memset(el.data(), ' ', cap);
        size_t len = i - start;
        if (len > cap) { len = cap; overflow = true; }
        if (len) std::memcpy(el.data(), p + start, len);
        ++rec;
        start = i + 1;
    }
    // 1 = a record wider than its element (END-OF-RECORD); 2 = more records
    // than elements (the internal file's END-OF-FILE, gfortran -1).
    if (past_end) return 2;
    return overflow ? 1 : 0;
}

template<typename Target>
struct sprintf_array_builder {
    sprintf_sink _sink;
    sprintf_builder<sprintf_sink> _b;
    // Set only when the target was handed over as an RVALUE — a SECTION
    // expression (``r(3:9,1)``), which the array's ``operator()`` returns as
    // a temporary view.  The view is a pointer plus offsets, so it owns
    // nothing and moving it here keeps it alive for the statement; an LVALUE
    // target (a whole array) stays referenced, never copied (copying an
    // owning array would duplicate its storage and the writes would be lost).
    std::optional<Target> _owned;
    Target& target;

    sprintf_array_builder(Target& t, const char* fmt)
        : _b(_sink, fmt, /*keep_trailing_records=*/true), target(t) {
        _b.set_array_records();
    }
    sprintf_array_builder(Target&& t, const char* fmt)
        : _b(_sink, fmt, /*keep_trailing_records=*/true),
          _owned(std::move(t)), target(*_owned) {
        _b.set_array_records();
    }
    sprintf_array_builder(Target& t, std::string&& fmt)
        : _b(_sink, std::move(fmt), /*keep_trailing_records=*/true), target(t) {
        _b.set_array_records();
    }
    sprintf_array_builder(Target&& t, std::string&& fmt)
        : _b(_sink, std::move(fmt), /*keep_trailing_records=*/true),
          _owned(std::move(t)), target(*_owned) {
        _b.set_array_records();
    }
    sprintf_array_builder(const sprintf_array_builder&) = delete;
    sprintf_array_builder& operator=(const sprintf_array_builder&) = delete;

    template<typename T>
    sprintf_array_builder& operator,(const T& val) { _b, val; return *this; }

    // Specifier modifiers the statement chain may append.  They belong to
    // the record formatting, so they bind on the inner builder; the array
    // distribution happens afterwards, in the destructor.
    template<typename T>
    sprintf_array_builder& iostat(T& v) { _b.iostat(v); return *this; }
    sprintf_array_builder& err_condition(bool& flag) {
        _b.err_condition(flag); return *this;
    }

    // Each record goes to the next ELEMENT; a record that does not fit is
    // truncated to the element's length (the element IS the record, so it
    // cannot grow — F2018 12.6.2.2), and records past the last element are
    // discarded.  An element's unwritten trailing part is blank-filled, the
    // same padding a whole-variable internal WRITE applies.
    //
    // A truncated record is the END-OF-RECORD condition a scalar internal
    // WRITE reports through ``internal_write_iostat``: the element is that
    // record's whole extent, so a record wider than it did not fit.  It is
    // reported AFTER the inner builder's own finish() (which answers 0 when
    // the 4096-byte collection buffer held the whole stream), so the IOSTAT
    // a statement observes is the one its TARGET implies — measured on
    // gap_dg_arrayio_3, where gfortran answers -2.
    ~sprintf_array_builder() {
        _b.finish();
        const int _ar = _sprintf_array_distribute(target, _b.text(), _b.text_size());
        if (_ar == 2) _b.report_record_end();
        else if (_ar == 1) _b.report_record_overflow();
    }
};

template<typename Target>
inline sprintf_array_builder<Target> sprintf_array(Target& target,
                                                   const char* fmt) {
    return sprintf_array_builder<Target>(target, fmt);
}

// A SECTION target is a prvalue view, so it binds to the rvalue overload.
template<typename Target>
inline sprintf_array_builder<Target> sprintf_array(Target&& target,
                                                   const char* fmt) {
    return sprintf_array_builder<Target>(std::move(target), fmt);
}

// Scalar CHARACTER format operands (including assumed-length `fstring_view`,
// substrings, deferred-length `fortran_char`, and `fstring<N>`).
template<typename Target, typename Fmt,
         std::enable_if_t<_is_scalar_char_fmt_v<Fmt>, int> = 0>
inline sprintf_array_builder<Target> sprintf_array(Target& target,
                                                   const Fmt& fmt) {
    return sprintf_array_builder<Target>(target, _materialize_char_fmt(fmt));
}
template<typename Target, typename Fmt,
         std::enable_if_t<!std::is_lvalue_reference_v<Target>
                          && _is_scalar_char_fmt_v<Fmt>, int> = 0>
inline sprintf_array_builder<Target> sprintf_array(Target&& target,
                                                   const Fmt& fmt) {
    return sprintf_array_builder<Target>(std::move(target),
                                         _materialize_char_fmt(fmt));
}

// ── List-directed sprintf (no format string) ──
// For internal WRITE with list-directed formatting.
// Formats each value using write_default_fp into a temp buffer,
// then copies result to the target fstring.
template<typename Target>
struct sprintf_list_builder {
    using _target_t = std::conditional_t<std::is_same_v<Target, fstring_view>,
                                         fstring_view, Target&>;
    _target_t target;
    char _buf[512];
    size_t _pos;
    // IOSTAT= target of the internal WRITE, when the statement carried one.
    iostat_var iostat_ptr;
    // The statement's ERR= branch flag, bound and assigned exactly as the
    // formatted builder's is (see sprintf_builder::err_condition): a
    // list-directed field that does not fit the record is the same condition
    // internal_write_iostat reports, with the same per-processor answer to
    // whether it is an error (internal_overflow_is_error).
    bool* err_flag = nullptr;
    // ``finish()`` runs at most once (destructor and an explicit caller).  An
    // ARRAY internal file needs the record text before its own destructor
    // distributes it across the elements.
    bool _finished = false;
    sprintf_list_builder(_target_t t) : target(t), _pos(0) { _buf[0] = '\0'; }

    template<typename T>
    sprintf_list_builder& iostat(T& v) { iostat_ptr.bind(v); return *this; }

    sprintf_list_builder& err_condition(bool& flag) { err_flag = &flag; return *this; }

    // The ARRAY internal file's record did not fit its element — the same
    // END-OF-RECORD condition a scalar internal WRITE reports, through the
    // same pair (see ``sprintf_builder::report_record_overflow``).
    void report_record_overflow() {
        if (!iostat_ptr.is_bound() && !err_flag) return;
        internal_write_iostat(iostat_ptr, 1, 0);
        if (internal_overflow_is_error && err_flag) *err_flag = true;
    }
    // The ARRAY internal file ran out of RECORDS: its END-OF-FILE answer
    // (gfortran -1), which ERR= does not catch.
    void report_record_end() {
        if (iostat_ptr.is_bound()) iostat_ptr.assign(iostat_end);
    }

    sprintf_list_builder(const sprintf_list_builder&) = delete;
    sprintf_list_builder& operator=(const sprintf_list_builder&) = delete;

    // Element type of an ARRAY-shaped operand, when it is accessible
    // through the container interface's ``flat_elem`` (the same hook every
    // other array walk in this runtime uses).
    template<typename T, typename = void>
    struct _elem_of { using type = void; };
    template<typename T>
    struct _elem_of<T, std::void_t<decltype(
        std::declval<const T&>().flat_elem(0))>> {
        using type = std::decay_t<decltype(
            std::declval<const T&>().flat_elem(0))>;
    };

    // The ELEMENT COUNT of an array operand: ``ws_elem_count``, declared at
    // namespace scope above so this builder, ``write_builder`` and the
    // formatted paths all read the same answer.  (``fstrs_view``'s ``size()``
    // is its ELEMENT LENGTH while ``count()`` is the element count, so a walk
    // that spells ``size()`` writes the wrong number of fields for it.)

    // One CHARACTER item, list-directed.
    //
    // The separator is measured, not assumed (gfortran 15): a blank is
    // inserted before the FIRST character value of a run and never between
    // consecutive ones — ``write(buf,*) 'ab','cd'`` gives " abcd", while
    // ``write(buf,*) 'cd',5`` gives " cd" followed by the integer's own
    // field.  ``_last_char`` is that "run" state; every numeric branch
    // clears it.
    //
    // *padded* selects the two widths the same reference distinguishes: a
    // SCALAR character value is written with its trailing blanks removed
    // (F2018 13.10.4.2), while an ARRAY's element is written at its declared
    // length (``character(8) :: v(3)`` gives "a b     cd      ef").
    bool _last_char = false;
    void _put_char(const char* p, size_t n, bool padded = false) {
        if (!_last_char && _pos + 1 < sizeof(_buf)) _buf[_pos++] = ' ';
        _last_char = true;
        size_t et = n;
        if (p && !padded) { while (et > 0 && p[et - 1] == ' ') --et; }
        if (et > sizeof(_buf) - _pos - 1) et = sizeof(_buf) - _pos - 1;
        if (et > 0 && p) memcpy(_buf + _pos, p, et);
        _pos += et;
        _buf[_pos] = '\0';
    }

    // ── A GROUP of part references over one array ──
    // The list-directed internal-file twin: an array of a derived type
    // contributes each ELEMENT's components, in element order (F2018
    // 12.6.4.8).  See ``part_ref_rows`` in part_ref.h.
    template<typename Base, typename... Accs>
    sprintf_list_builder& operator,(
            const f2c::part_ref_rows<Base, Accs...>& rows) {
        rows.for_each([this](const auto& v) { (*this), v; });
        return *this;
    }

    template<typename T>
    sprintf_list_builder& operator,(const T& val) {
        char tmp[128];
        if constexpr (is_fstring<typename _elem_of<T>::type>::value
                      || is_fstring_dyn<typename _elem_of<T>::type>::value) {
            // An ARRAY of CHARACTER — ``character(:), allocatable :: v(:)``
            // written list-directed is one field per element, in storage
            // order (gap_dg_deferred_type_component_3).
            //
            // This branch comes FIRST, before the ""is a CHARACTER value"'
            // one, because the two are not disjoint by that test alone: an
            // ``fstrs_view`` is registered as a CHARACTER (it has the same
            // ``data()``/``capacity()`` read surface) while being an ARRAY
            // whose ``capacity()`` is its ELEMENT LENGTH.  Taking the value
            // branch for one emitted the first element alone — measured on
            // gap_dg_nested_array_constructor_3, whose ``write(*,*) str``
            // printed "" ac"" where the reference prints "" acac"".  An
            // object whose ``flat_elem(0)`` names an element is an array of
            // whatever that element is, and ``_elem_of`` is the local trait
            // that asks exactly that.
            //
            // The COUNT is ``element_count``'s answer, never ``size()``: on
            // an ``fstrs_view`` those are different numbers (the element
            // LENGTH vs the element count), and that accessor is the one
            // spelling that reads the right one for every array
            // representation.
            const int _n = static_cast<int>(ws_elem_count(val));
            for (int _i = 0; _i < _n; ++_i) {
                const auto& _e = val.flat_elem(_i);
                _put_char(_e.data(), _e.capacity(), true);
            }
            return *this;
        } else if constexpr (is_fstring<T>::value || is_fstring_dyn<T>::value) {
            // A CHARACTER VALUE of any storage shape — fstring<N>, the
            // deferred-length forms, a substring section (substr_proxy).
            // Taken here for the shapes that have no dedicated overload
            // below; without it a section fell through to the integer branch
            // and did not even compile ("invalid cast from substr_proxy to
            // int", gap_dg_associate_23).
            _put_char(val.data(), val.capacity());
            return *this;
        } else if constexpr (std::is_same_v<T, bool>) {
            // Fortran LOGICAL: list-directed output spells " T"/" F", never
            // the storage value.  The emitter tags every LOGICAL kind with
            // f2c::as_logical (→ bool) and logical expression results lower
            // to bool directly, so bool is the logical vocabulary of this
            // path.  Must precede is_integral_v below, which bool satisfies.
            snprintf(tmp, sizeof(tmp), " %c", val ? 'T' : 'F');
            _last_char = false;
        } else if constexpr (std::is_same_v<std::decay_t<T>, std::string>) {
            // A CHARACTER value the runtime computed (a substring, a
            // concatenation) already carries its own length; list-directed
            // output is the trimmed text, with no field padding.
            _put_char(val.data(), val.size());
            return *this;
        } else if constexpr (std::is_convertible_v<T, const char*>) {
            // A CHARACTER LITERAL in the I/O list (``write(msg,*) 'a'``)
            // arrives as ``const char[N]`` — a CHARACTER value like any
            // other, written as its trimmed text.  Falling through to the
            // generic arm below cast the POINTER to ``int``
            // ("cast from 'const char*' to 'int' loses precision",
            // measured: gap_dg_write_zero_array).
            // Written at its DECLARED length, like any other CHARACTER
            // value in list-directed output: gfortran keeps a literal's
            // trailing blanks (``write(m,*) 'x = ', 'a'`` gives " x = a"),
            // and trimming them here would drop the separator-adjacent
            // space the reference emits.
            _put_char(val, std::char_traits<char>::length(val), true);
            return *this;
        } else if constexpr (has_size_and_bracket<T>::value) {
            // An ARRAY-shaped item that is not a CHARACTER array: list-
            // directed output writes one field per element, in storage
            // order (F2018 13.10.3.2 — the I/O list item is the array's
            // elements).  Each element goes through this same overload, so
            // an array and a scalar spell a value identically.  Without
            // this the array reached the integer branch and did not compile
            // ("invalid cast from part_ref_view to int",
            // gap_dg_arrayio_derived_1).
            const int _n = static_cast<int>(val.size());
            for (int _i = 0; _i < _n; ++_i) (*this), val.flat_elem(_i);
            return *this;
        } else if constexpr (std::is_same_v<T, f2c_i4> || std::is_integral_v<T>) {
            snprintf(tmp, sizeof(tmp), "%12d", (int)val);
            _last_char = false;
        } else if constexpr (std::is_same_v<T, f2c_r4>) {
            std::string s = fortran_list_real<9>((double)val);
            snprintf(tmp, sizeof(tmp), "%s", s.c_str());
            _last_char = false;
        } else if constexpr (std::is_same_v<T, f2c_r8>) {
            std::string s = fortran_list_real<F2C_SIGD_R8>(val);
            snprintf(tmp, sizeof(tmp), "%s", s.c_str());
            _last_char = false;
        } else if constexpr (std::is_floating_point_v<T>) {
            std::string s = fortran_list_real_ld(static_cast<long double>(val));
            snprintf(tmp, sizeof(tmp), "%s", s.c_str());
            _last_char = false;
        } else {
            snprintf(tmp, sizeof(tmp), " %d", (int)val);
            _last_char = false;
        }
        size_t clen = strlen(tmp);
        if (clen > sizeof(_buf) - _pos - 1)
            clen = sizeof(_buf) - _pos - 1;
        memcpy(_buf + _pos, tmp, clen);
        _pos += clen;
        _buf[_pos] = '\0';
        return *this;
    }

    // ── Tagged logical array ──
    // f2c::as_logical(<array-shaped logical item>) yields one canonical
    // element per element in storage order; emit one T/F field each.
    sprintf_list_builder& operator,(const std::vector<f2c_l4>& vals) {
        for (const f2c_l4& v : vals) (*this), static_cast<bool>(v);
        return *this;
    }

    // ── fstring specialization ──
    template<size_t M>
    sprintf_list_builder& operator,(const f2c::fstring<M>& val) {
        size_t et = val.len_trim();
        if (et > sizeof(_buf) - _pos - 1) et = sizeof(_buf) - _pos - 1;
        if (et > 0) memcpy(_buf + _pos, val.data(), et);
        _pos += et;
        _buf[_pos] = '\0';
        return *this;
    }
    sprintf_list_builder& operator,(const f2c::fstring_view& val) {
        size_t et = val.len_trim();
        if (et > sizeof(_buf) - _pos - 1) et = sizeof(_buf) - _pos - 1;
        if (et > 0) memcpy(_buf + _pos, val.data(), et);
        _pos += et;
        _buf[_pos] = '\0';
        return *this;
    }
    sprintf_list_builder& operator,(const f2c::fstring_dyn& val) {
        size_t et = val.len_trim();
        if (et > sizeof(_buf) - _pos - 1) et = sizeof(_buf) - _pos - 1;
        if (et > 0) memcpy(_buf + _pos, val.data(), et);
        _pos += et;
        _buf[_pos] = '\0';
        return *this;
    }
    sprintf_list_builder& operator,(const f2c::fortran_char& val) {
        size_t et = val.len_trim();
        if (et > sizeof(_buf) - _pos - 1) et = sizeof(_buf) - _pos - 1;
        if (et > 0) memcpy(_buf + _pos, val.data(), et);
        _pos += et;
        _buf[_pos] = '\0';
        return *this;
    }

    void finish() {
        if (_finished) return;
        _finished = true;
        // The record is the whole CHARACTER variable, and a list-directed
        // field that does not fit it is reported exactly like a formatted
        // overflow (see internal_write_iostat: the processors' codes differ
        // — gfortran -2, ifort 66 — and are measured for both statement
        // shapes).
        const bool overflow =
            internal_write_iostat(iostat_ptr, std::strlen(_buf), target.capacity());
        // The ERR= branch reads the flag this statement bound, for the
        // condition the processors file as an error (see
        // internal_overflow_is_error — gfortran does not, ifort does).
        if (err_flag) *err_flag = overflow && internal_overflow_is_error;
        target = _buf;
    }

    ~sprintf_list_builder() { finish(); }

    // ── Implied-DO ──
    template<typename Func, typename R>
    sprintf_list_builder& operator,(const implied_do<Func, R>& ido) {
        ido.for_each([this](const auto& val) {
            (*this), val;
        });
        return *this;
    }

    // ── Implied-DO ref ──
    template<typename T>
    sprintf_list_builder& operator,(const implied_do_ref<T>& ido) {
        ido.for_each([this](const auto& val) {
            (*this), val;
        });
        return *this;
    }
};

template<typename Target,
         std::enable_if_t<!std::is_same_v<std::decay_t<Target>, fstring_view>, int> = 0>
inline sprintf_list_builder<Target> sprintf(Target& target) {
    return sprintf_list_builder<Target>(target);
}
inline sprintf_list_builder<fstring_view> sprintf(fstring_view target) {
    return sprintf_list_builder<fstring_view>(target);
}

// ── Array internal file, list-directed ────────────────────────────
//
// Fortran:  CHARACTER(LEN=24) :: ioline(2)
//           WRITE (ioline, *) -56          ! the record is the FIRST element
//
// Same array internal file as the formatted form (records ARE elements),
// except that list-directed output produces one record, so the text is
// placed in the first element and the remaining elements are untouched
// (measured: gfortran leaves ioline(2) unchanged).  ``sprintf_list_sink``
// lets the ordinary list-directed builder format that record unchanged —
// the builder writes its text through ``target = _buf`` and asks the target
// for ``capacity()``, which the sink provides.
struct sprintf_list_sink {
    char buf[512];
    size_t capacity() const { return sizeof(buf); }
    sprintf_list_sink& operator=(const char* s) {
        std::strncpy(buf, s, sizeof(buf) - 1);
        buf[sizeof(buf) - 1] = '\0';
        return *this;
    }
};

template<typename Target>
struct sprintf_array_list_builder {
    sprintf_list_sink _sink;
    sprintf_list_builder<sprintf_list_sink> _b;
    // SECTION targets arrive as prvalues; keeping the view alive here is the
    // same contract as sprintf_array_builder's _owned (an lvalue target is
    // referenced, never copied).
    std::optional<Target> _owned;
    Target& target;

    explicit sprintf_array_list_builder(Target& t) : _b(_sink), target(t) {}
    explicit sprintf_array_list_builder(Target&& t)
        : _b(_sink), _owned(std::move(t)), target(*_owned) {}
    sprintf_array_list_builder(const sprintf_array_list_builder&) = delete;
    sprintf_array_list_builder& operator=(const sprintf_array_list_builder&) = delete;

    template<typename T>
    sprintf_array_list_builder& operator,(const T& val) { _b, val; return *this; }

    template<typename T>
    sprintf_array_list_builder& iostat(T& v) { _b.iostat(v); return *this; }
    sprintf_array_list_builder& err_condition(bool& flag) {
        _b.err_condition(flag); return *this;
    }

    ~sprintf_array_list_builder() {
        _b.finish();
        const int _ar = _sprintf_array_distribute(
            target, _sink.buf, std::strlen(_sink.buf));
        if (_ar == 2) _b.report_record_end();
        else if (_ar == 1) _b.report_record_overflow();
    }
};

template<typename Target>
inline sprintf_array_list_builder<Target> sprintf_array(Target& target) {
    return sprintf_array_list_builder<Target>(target);
}
template<typename Target>
inline sprintf_array_list_builder<Target> sprintf_array(Target&& target) {
    return sprintf_array_list_builder<Target>(std::move(target));
}

// ── Helper: normalise char → const char* for snprintf ──
// snprintf %s with a char argument is UB; wrap it to a single-char string.
template<typename T>
inline T&& _sprintf_arg(T&& arg) { return std::forward<T>(arg); }
inline const char* _sprintf_arg(char c) {
    thread_local char _f2c_buf[2] = "";
    _f2c_buf[0] = c;
    return _f2c_buf;
}

// ── Single-format sprintf (variadic) ──
// Formats values according to Fortran format, strips trailing newline,
// writes result into an fstring<N> target.
// Usage: f2c::sprintf_to(buf, "(i1,a1)", i, "*");
template<size_t N, typename... Args>
inline void sprintf_to(fstring<N>& target, const char* fmt, Args... args) {
    std::string pf = fortran_format_to_printf(fmt);
    while (!pf.empty() && (pf.back() == '\n' || pf.back() == '\r'))
        pf.pop_back();
    char buf[256];
    snprintf(buf, sizeof(buf), pf.c_str(), _sprintf_arg(args)...);
    target = buf;
}

// ── sprintf_to for substring target ──
// Formats values, strips newline, copies to target(start..end).
// Usage: f2c::sprintf_to(buf(2:3), "(i1,a1)", i, "*");
// In C++: f2c::sprintf_sub(buf, start, end, fmt, args...);
template<size_t N, typename... Args>
inline void sprintf_sub(fstring<N>& target, int start, int end, const char* fmt, Args... args) {
    std::string pf = fortran_format_to_printf(fmt);
    while (!pf.empty() && (pf.back() == '\n' || pf.back() == '\r'))
        pf.pop_back();
    char buf[256];
    snprintf(buf, sizeof(buf), pf.c_str(), _sprintf_arg(args)...);
    for (int k = start, j = 0; k <= end && buf[j]; k++, j++)
        target(k) = buf[j];
}

inline void write_unformatted(int unit, const void* data, size_t size) {
    FILE* fp = units().get_transfer_fp(unit);
    if (fp) fwrite(data, 1, size, fp);
}

inline void read_unformatted(int unit, void* data, size_t size) {
    FILE* fp = units().get_transfer_fp(unit);
    if (fp) fread(data, 1, size, fp);
}

// ═══════════════════════════════════════════════════════════════
// IOLENGTH= of an item with a run-time extent (F2018 R1216)
//
// The length of an item list is the sum of its items' FORTRAN storage sizes.
// A size that is a compile-time constant is folded by the conversion; these
// helpers answer the remaining shapes — an array or section whose element
// count is a run-time value — as element size times element count, walked
// through the SAME accessors every other array-operand path uses.
//
// The element size is the SCALAR's storage size, never ``sizeof`` of a
// derived type: a Fortran object's size is the sum of its components, with
// no inter-component padding (see the lowering's ``_static_storage_size``,
// which folds every shape it can for this reason).
// ═══════════════════════════════════════════════════════════════
template<typename T, typename = void>
struct io_scalar_length {
    static long long value(const T&) { return (long long)sizeof(T); }
};
template<size_t N>
struct io_scalar_length<fstring<N>> {
    static long long value(const fstring<N>&) { return (long long)N; }
};
template<>
struct io_scalar_length<fstring_view> {
    static long long value(const fstring_view& v) { return (long long)v.len(); }
};
template<>
struct io_scalar_length<fstring_dyn> {
    static long long value(const fstring_dyn& v) { return (long long)v.size(); }
};

template<typename T,
         std::enable_if_t<!has_size_and_bracket<T>::value
                          && !std::is_array_v<T>, int> = 0>
inline long long io_item_length(const T& v) {
    return io_scalar_length<std::decay_t<T>>::value(v);
}

inline long long io_item_length(const fstrs_view& a) {
    return static_cast<long long>(a.count()) * static_cast<long long>(a.len());
}

template<typename T, int D>
inline long long io_item_length(const f2c::arr<T, D>& a) {
    if (a.capacity() == 0) return 0;
    return (long long)a.capacity()
           * io_scalar_length<std::decay_t<T>>::value(a.flat_elem(0));
}

template<typename T, int D>
inline long long io_item_length(const f2c::fortran_array<T, D>& a) {
    if (a.size() == 0) return 0;
    if constexpr (is_fstring<std::decay_t<T>>::value
                  && _ptr_runtime_char<std::decay_t<T>>::value) {
        return (long long)a.size() * (long long)a.elem_len_bytes();
    } else {
        return (long long)a.size()
               * io_scalar_length<std::decay_t<T>>::value(a(1));
    }
}

// Any other array-shaped operand (a section view, a part reference, ...
// the trait ``has_size_and_bracket`` names, the same one the internal-WRITE
// arrays use).
template<typename T,
         std::enable_if_t<has_size_and_bracket<T>::value
                          && !_is_arr_type<std::decay_t<T>>::value, int> = 0>
inline long long io_item_length(const T& a) {
    if (a.size() == 0) return 0;
    using E = std::decay_t<decltype(a.flat_elem(0))>;
    if constexpr (_io_has_elem_len<T>::value && is_fstring<E>::value
                  && _ptr_runtime_char<E>::value) {
        return (long long)a.size() * (long long)a.elem_len_bytes();
    } else {
        return (long long)a.size()
               * io_scalar_length<E>::value(a.flat_elem(0));
    }
}

// ═══════════════════════════════════════════════════════════════
// DEFINED-I/O internal transfer (F2018 12.6.4.8)
//
//   Fortran:  WRITE (msg, '(DT)') obj        ! obj has generic write(formatted)
//   C++:      f2c::internal_io_begin();
//             ...call the type's defined-I/O procedure with unit -10...
//             f2c::internal_io_end(msg);
//
// The procedure's own transfers go through the ordinary write path with
// the unit number the processor handed it (``internal_unit_number``), and
// the builder appends each statement's formatted text to the frame's
// ``text`` (see runtime/unit_manager.h).  ``internal_io_end`` distributes
// that stream into the parent's CHARACTER internal file:
//
//   * a CHARACTER ARRAY is a file whose RECORDS are its elements (F2018
//     12.6.2.2), so the text is split at the record breaks the FORMAT
//     produced and one padded record is stored per element — the same
//     distribution a whole-variable internal WRITE performs
//     (``_sprintf_array_distribute``);
//   * a scalar CHARACTER internal file has one record, so the whole text
//     becomes it.  Measured on gfortran: several transfers inside the
//     procedure concatenate into that one record.
// ═══════════════════════════════════════════════════════════════
// A CHARACTER ARRAY (as opposed to one CHARACTER object): its flat ELEMENT is
// itself a string, i.e. it states a capacity of its own.  Asked of the element
// because ``fstring<N>`` has a ``flat_elem`` too (it yields the raw ``char``),
// and dispatching a scalar internal file down the array path would then
// distribute one record per character.
template<typename T, typename = void>
struct is_char_array_like : std::false_type {};
template<typename T>
struct is_char_array_like<T, std::void_t<decltype(
    std::declval<T&>().flat_elem(0).capacity())>> : std::true_type {};

// Continue a LIST-DIRECTED record: write the value separator this item owes
// and leave the record OPEN.
//
// A defined-I/O call hands the transfer to a procedure that writes through
// the unit itself, so the call site owes whatever a list-directed item owes
// between two values — the separator — and must not terminate the record
// while the statement still has items to transfer (measured:
// gap_dg_pr106731's ``print *, 'n=',n,automatic``, ONE record on both
// reference compilers).  A previous non-advancing piece stages its own
// separator on the unit (see write_builder's constructor), so this hook
// settles that first and then emits the one this item owes.
inline void listdirected_continue(int unit) {
    if (unit <= 0) return;
    UnitManager& U = units();
    UnitInfo& info = U.get_info(unit);
#ifdef F2C_COMPILER_IFORT
    // ifort opens the DEFINED-I/O item's transfer straight after the
    // previous value's field, with no separator of its own; gfortran writes
    // one.  Both are conforming (F2018 12.6.4.8.2 leaves the procedure's own
    // leading text to the procedure), and the divergence is the same kind
    // this header already states for list_directed_wraps.  Measured on
    // gap_dg_pr106731's ``print *, 'n=',n,automatic``: gfortran writes
    // "n=           1 dummy     42.34675", ifort "n=           1dummy     42.34675".
#else
    if (info.fp) fputc(' ', info.fp);
#endif
    info.sep_pending = false;
    info.record_open = true;
}

// END a LIST-DIRECTED record that a run of defined-I/O items left OPEN.
//
// The companion of ``listdirected_continue``.  A defined-I/O ARRAY item is
// one call PER ELEMENT (F2018 12.6.4.8.2 in array element order), and which
// element is the last one is a RUN-TIME fact (``size(item)``), so the call
// sites cannot decide it: each element continues the record, and the loop
// ends it once afterwards.  Without this the last element either advanced
// the record itself (putting the earlier elements on their own lines) or
// left it unterminated.
inline void listdirected_end(int unit) {
    if (unit <= 0) return;
    UnitManager& U = units();
    UnitInfo& info = U.get_info(unit);
    // The callee's own transfer may ALREADY have terminated the record (a
    // defined-I/O procedure writing with an advancing WRITE does exactly
    // that), and a list-directed record owes exactly ONE terminator.  Emitting
    // a second one produced a blank line after every such statement
    // (measured: gap_dg_pr106731 printed ``n= 1 dummy  42.34675`` followed by
    // an empty line).  ``record_open`` is the unit's own statement of "the
    // record is still unterminated", which is this hook's whole question.
    if (info.record_open && info.fp) fputc('\n', info.fp);
    info.record_open = false;
    info.sep_pending = false;
}

// Push a frame for one defined-I/O transfer of an INTERNAL file.  The
// generated statement calls this immediately before the procedure and
// ``internal_io_end`` immediately after it.
inline void internal_io_begin() {
    internal_io_frame* fr = new internal_io_frame();
    fr->fp = open_memstream(&fr->buf, &fr->size);
    fr->prev = internal_io_top;
    internal_io_top = fr;
}

// Pop the frame and store its formatted stream into the CHARACTER
// internal-file target *dest*.  ``Target&`` is `fstring<N>`,
// `fstring_view`, `fstring_dyn`, or an array of them; nothing here names a
// type, so no declaration in the generated code has to.
template<typename Target>
inline void internal_io_end(Target& dest) {
    internal_io_frame* fr = internal_io_top;
    if (fr == nullptr) return;
    internal_io_top = fr->prev;
    const std::string& text = fr->text;
    if constexpr (is_char_array_like<Target>::value) {
        // A CHARACTER ARRAY: one record per element, in element order.
        _sprintf_array_distribute(dest, text.data(), text.size());
    } else {
        // A scalar internal file: its one record is the whole stream.  The
        // record breaks a FORMAT carried are not characters of an internal
        // file, so they are dropped (measured: gfortran concatenates the
        // procedure's transfers into the one record).
        std::string flat;
        flat.reserve(text.size());
        for (char c : text) if (c != '\n') flat.push_back(c);
        const size_t cap = dest.capacity();
        if (cap) {
            std::memset(dest.data(), ' ', cap);
            size_t n = flat.size() < cap ? flat.size() : cap;
            if (n) std::memcpy(dest.data(), flat.data(), n);
        }
    }
    if (fr->fp) fclose(fr->fp);
    delete fr;
}

} // namespace f2c

// ── I/O support for f2c::data_var ──────────────────────────────
// Unwrap data_var before formatting to avoid template mismatch

#include "f2c_data.h"

namespace f2c {

template<typename T>
inline void write_default_fp(FILE* fp, const data_var<T>& dv) {
    write_default_fp(fp, static_cast<const T&>(dv));
}

template<typename T>
inline void write_default_nospace_fp(FILE* fp, const data_var<T>& dv) {
    write_default_nospace_fp(fp, static_cast<const T&>(dv));
}


#if defined(F2C_RT_EXTERN_DECL)
extern template std::string fortran_list_real<9>(double);
extern template std::string fortran_list_real<17>(double);
extern template std::string fortran_marker_to_string<float>(const std::string&, const float&);
extern template std::string fortran_marker_to_string<double>(const std::string&, const double&);
extern template std::string fortran_marker_to_string<int32_t>(const std::string&, const int32_t&);
extern template std::string fortran_marker_to_string<int64_t>(const std::string&, const int64_t&);
extern template std::string fortran_marker_to_string<bool>(const std::string&, const bool&);
extern template void write_builder::write_one_fmt<float>(const float&);
extern template void write_builder::write_one_fmt<double>(const double&);
extern template void write_builder::write_one_fmt<int32_t>(const int32_t&);
extern template void write_builder::write_one_fmt<int64_t>(const int64_t&);
extern template void write_builder::write_one_fmt<bool>(const bool&);
#endif

} // namespace f2c
