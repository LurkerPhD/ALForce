// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — Fortran FORMAT → C++ format conversion
//
// Converts Fortran format specifiers to C printf/scanf format strings.
// Handles: I, F, E, D, A, L, X, /, repeat counts, nested groups.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <string>
#include <cstring>
#include <cstdio>
#include <cstdlib>

namespace f2c {

// ── Format conversion ──────────────────────────────────────────

// Convert a Fortran FORMAT string to a C printf-style format.
// e.g. "(I5, F10.3)"  →  "%5d %10.3f"
//      "(I5,1X,F10.3)" → "%5d %10.3f"
//      "(A)"           → "%s"
//      "(L1)"          → "%d"
inline std::string fortran_format_to_printf(const char* fmt) {
    if (!fmt || !*fmt) return "%g\n";

    std::string result;
    const char* p = fmt;

    // Skip leading '(' and trailing ')'
    if (*p == '(') p++;

    while (*p && *p != ')') {
        char c = *p;

        // Skip commas outside nested groups
        if (c == ',') { p++; continue; }
        if (c == '/') { result += "\n"; p++; continue; }
        if (c == ':') { p++; continue; }  // colon: stop if no more items
        if (c == '$') { p++; continue; } // suppress newline

        // Repeat count
        int repeat = 0;
        while (*p >= '0' && *p <= '9') {
            repeat = repeat * 10 + (*p - '0');
            p++;
        }
        if (repeat == 0) repeat = 1;
        // If we parsed digits but next char isn't a format spec, backtrack
        if (repeat > 1 && *p && !strchr("IFEDALXG", *p) && *p != '(') {
            repeat = 1;
            p = p - 1;  // TODO: proper backtrack
        }

        c = *p;
        if (!c || c == ')' || c == ',') break;

        switch (c) {
            case 'I': case 'i': { // Integer
                // Parse width: Iw or Iw.m
                int w = 0;
                p++; while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                if (w == 0) w = 12;
                for (int r = 0; r < repeat; r++) result += "%" + std::to_string(w) + "d";
                break;
            }
            case 'F': case 'f': { // Float
                int w = 0, d = 0;
                p++; while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                if (*p == '.') { p++; while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); p++; } }
                if (w == 0) w = 12; if (d == 0) d = 6;
                for (int r = 0; r < repeat; r++) result += "%" + std::to_string(w) + "." + std::to_string(d) + "f";
                break;
            }
            case 'E': case 'e': { // Scientific
                int w = 0, d = 0;
                p++; while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                if (*p == '.') { p++; while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); p++; } }
                if (w == 0) w = 12; if (d == 0) d = 6;
                for (int r = 0; r < repeat; r++) result += "%" + std::to_string(w) + "." + std::to_string(d) + "e";
                break;
            }
            case 'D': case 'd': { // Double precision (same as E in printf)
                int w = 0, d = 0;
                p++; while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                if (*p == '.') { p++; while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); p++; } }
                if (w == 0) w = 23; if (d == 0) d = 10;
                for (int r = 0; r < repeat; r++) result += "%" + std::to_string(w) + "." + std::to_string(d) + "e";
                break;
            }
            case 'A': case 'a': { // Character
                int w = 0;
                p++; while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                for (int r = 0; r < repeat; r++) result += "%s";
                break;
            }
            case 'L': case 'l': { // Logical
                int w = 0;
                p++; while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                for (int r = 0; r < repeat; r++) result += "%d";
                break;
            }
            case 'X': case 'x': { // Space
                for (int r = 0; r < repeat; r++) result += " ";
                p++;
                break;
            }
            case 'G': case 'g': { // General
                int w = 0, d = 0;
                p++; while (*p >= '0' && *p <= '9') { w = w * 10 + (*p - '0'); p++; }
                if (*p == '.') { p++; while (*p >= '0' && *p <= '9') { d = d * 10 + (*p - '0'); p++; } }
                for (int r = 0; r < repeat; r++) result += "%g";
                break;
            }
            case '(': { // Nested group
                p++;
                break;
            }
            case ')': {
                p++;
                break;
            }
            default: {
                // Literal character (e.g. '_' in quoted strings)
                result += c;
                p++;
                break;
            }
        }
    }

    // Add newline (unless suppressed)
    if (result.find('\n') == std::string::npos) {
        result += "\n";
    }
    return result;
}

// ── Write helpers ───────────────────────────────────────────────

// ── FILE*-level (internal, suffixed _fp) ────────────────────────

template<typename T>
inline void write_default_fp(FILE* fp, T val) {
    if constexpr (std::is_same_v<T, f2c_integer>) {
        fprintf(fp, F2C_FMT_INTEGER, val);
    } else if constexpr (std::is_same_v<T, f2c_real>) {
        fprintf(fp, F2C_FMT_REAL, (double)val);
    } else if constexpr (std::is_same_v<T, f2c_double>) {
        fprintf(fp, F2C_FMT_DOUBLE, val);
    } else if constexpr (std::is_same_v<T, f2c_logical>) {
        fprintf(fp, " %c", val.val ? 'T' : 'F');    // Fortran: T/F
    } else if constexpr (std::is_same_v<T, const char*> || std::is_same_v<T, char*>) {
        fprintf(fp, " %s", val);
    } else if constexpr (std::is_same_v<T, char>) {
        fprintf(fp, " %c", val);
    } else {
        // For f2c_string<N> types: use .data() and .capacity()
        fprintf(fp, " %.*s", (int)val.capacity(), val.data());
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
    } else {
        // f2c_string<N> — no leading space
        fprintf(fp, "%.*s", (int)val.capacity(), val.data());
    }
}

// ── Trait: detect f2c_string<N> types ──────────────────────────

template<typename T> struct is_f2c_string : std::false_type {};
template<size_t N> struct is_f2c_string<f2c_string<N>> : std::true_type {};

// ── List-directed write with comma operator ─────────────────────
// Usage: f2c::write_stmt(6), a, b, c;  // destructor calls write_end_record

struct write_list {
    FILE* fp;
    bool first = true;
    bool prev_char = false;

    explicit write_list(int unit) : fp(units().get_fp(unit)) {}

    write_list(const write_list&) = delete;
    write_list& operator=(const write_list&) = delete;

    ~write_list() {
        if (fp) write_end_record_fp(fp);
    }

    template<typename T>
    write_list& operator,(const T& val) {
        if (!fp) return *this;
        constexpr bool is_char = std::is_same_v<T, char> ||
                                 std::is_same_v<T, const char*> ||
                                 std::is_same_v<T, char*> ||
                                 is_f2c_string<T>::value;
        if constexpr (is_char) {
            if (!first && prev_char) {
                write_default_nospace_fp(fp, val);
            } else {
                write_default_fp(fp, val);
            }
            prev_char = true;
        } else {
            write_default_fp(fp, val);
            prev_char = false;
        }
        first = false;
        return *this;
    }
};

inline write_list write_stmt(int unit) {
    return write_list(unit);
}

// ── Format helpers ──────────────────────────────────────────────

inline void write_fmt_fp(FILE* fp, const char* fmt, ...) {
    va_list args;
    va_start(args, fmt);
    vfprintf(fp, fortran_format_to_printf(fmt).c_str(), args);
    va_end(args);
}

// ── Unit-based API (primary, matches Fortran write(unit, ...)) ──

// Formatted: write(6, '(f4.1)') val
inline void write_fmt(int unit, const char* fmt, ...) {
    FILE* fp = units().get_fp(unit);
    if (!fp) return;
    va_list args;
    va_start(args, fmt);
    vfprintf(fp, fortran_format_to_printf(fmt).c_str(), args);
    va_end(args);
}

// List-directed: write(6, *) val
template<typename T>
inline void write_default(int unit, T val) {
    write_default_fp(units().get_fp(unit), val);
}

// List-directed without leading space (consecutive character items)
template<typename T>
inline void write_default_nospace(int unit, T val) {
    write_default_nospace_fp(units().get_fp(unit), val);
}

// End of record (newline after list-directed output)
inline void write_end_record(int unit) {
    write_end_record_fp(units().get_fp(unit));
}

// Raw fprintf wrapper — for cases that bypass FORMAT conversion
inline void fprint(int unit, const char* fmt, ...) {
    FILE* fp = units().get_fp(unit);
    if (!fp) return;
    va_list args;
    va_start(args, fmt);
    vfprintf(fp, fmt, args);
    va_end(args);
}

// ── Unformatted (binary) I/O ────────────────────────────────────

inline void write_unformatted(int unit, const void* data, size_t size) {
    FILE* fp = units().get_fp(unit);
    if (!fp) return;
    fwrite(data, 1, size, fp);
}

inline void read_unformatted(int unit, void* data, size_t size) {
    FILE* fp = units().get_fp(unit);
    if (!fp) return;
    fread(data, 1, size, fp);
}

} // namespace f2c
