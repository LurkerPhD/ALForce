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
#include <type_traits>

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
        if (repeat > 1 && *p && !strchr("IFEDALXGifedalgx", *p) && *p != '(') {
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

template<typename T>
inline void write_default_fp(FILE* fp, T val) {
    if constexpr (std::is_same_v<T, f2c_integer>) {
        fprintf(fp, F2C_FMT_INTEGER, val);
    } else if constexpr (std::is_same_v<T, f2c_real>) {
#ifdef F2C_REAL_IS_DOUBLE
        fprintf(fp, F2C_FMT_DOUBLE, val);
#else
        fprintf(fp, F2C_FMT_REAL, (double)val);
#endif
    }
#ifndef F2C_REAL_IS_DOUBLE
    else if constexpr (std::is_same_v<T, f2c_double>) {
        fprintf(fp, F2C_FMT_DOUBLE, val);
    }
#endif
    else if constexpr (std::is_same_v<T, f2c_logical>) {
        fprintf(fp, " %c", val.val ? 'T' : 'F');    // Fortran: T/F
    } else if constexpr (std::is_same_v<T, const char*> || std::is_same_v<T, char*>) {
        fprintf(fp, " %s", val);
    } else if constexpr (std::is_same_v<T, char>) {
        fprintf(fp, " %c", val);
    } else if constexpr (std::is_same_v<T, f2c_complex>) {
        fprintf(fp, " (" F2C_FMT_REAL "," F2C_FMT_REAL ")", (double)val.r, (double)val.i);
    } else if constexpr (std::is_same_v<T, f2c_dcomplex>) {
        fprintf(fp, " (" F2C_FMT_DOUBLE "," F2C_FMT_DOUBLE ")", val.r, val.i);
    } else if constexpr (std::is_integral_v<T>) {
        // Integer literal fallback (int, long, etc.)
        fprintf(fp, F2C_FMT_INTEGER, (long long)val);
    } else if constexpr (std::is_floating_point_v<T>) {
        // Float/double literal fallback
        fprintf(fp, F2C_FMT_DOUBLE, (double)val);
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
    } else if constexpr (std::is_same_v<T, f2c_complex>) {
        fprintf(fp, "(" F2C_FMT_REAL "," F2C_FMT_REAL ")", (double)val.r, (double)val.i);
    } else if constexpr (std::is_same_v<T, f2c_dcomplex>) {
        fprintf(fp, "(" F2C_FMT_DOUBLE "," F2C_FMT_DOUBLE ")", val.r, val.i);
    } else if constexpr (std::is_integral_v<T>) {
        fprintf(fp, F2C_FMT_INTEGER, (long long)val);
    } else if constexpr (std::is_floating_point_v<T>) {
        fprintf(fp, F2C_FMT_DOUBLE, (double)val);
    } else {
        // f2c_string<N> — no leading space
        fprintf(fp, "%.*s", (int)val.capacity(), val.data());
    }
}

// ── Trait: detect f2c_string<N> types ──────────────────────────

template<typename T> struct is_f2c_string : std::false_type {};
template<size_t N> struct is_f2c_string<f2c_string<N>> : std::true_type {};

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

struct write_builder {
    FILE* fp;
    const char* fmt = nullptr;          // nullptr → list-directed
    const char* advance_val = "YES";
    bool is_unformatted = false;

    // ── List-directed state ──
    bool first = true;
    bool prev_char = false;
    int item_index = 0;                 // for consuming format specifiers in order

    // ── Formatted constructor ──
    write_builder(FILE* f, const char* fm) : fp(f), fmt(fm) {}

    // ── List-directed constructor ──
    explicit write_builder(FILE* f) : fp(f) {}

    write_builder(const write_builder&) = delete;
    write_builder& operator=(const write_builder&) = delete;

    // ── Chainable options ──
    write_builder& advance(const char* v) { advance_val = v; return *this; }
    write_builder& unformatted()          { is_unformatted = true; return *this; }

    // ── Write a single formatted value by index ──
    void write_one_fmt(const auto& val) {
        if (!fp || !fmt) return;
        std::string pf = fortran_format_to_printf(fmt);
        while (!pf.empty() && (pf.back() == '\n' || pf.back() == '\r')) pf.pop_back();
        // Extract the Nth format specifier
        std::string specs[32]; int nspec = 0;
        const char* s = pf.c_str();
        while (*s && nspec < 32) {
            if (*s == '%') {
                const char* start = s++;
                while (*s && !isalpha((unsigned char)*s)) s++;
                if (*s) s++;
                specs[nspec++] = std::string(start, s - start);
            } else { s++; }
        }
        std::string use_fmt = (item_index < nspec) ? specs[item_index] : (nspec > 0 ? specs[0] : "%g");
        if (nspec > 0 && item_index >= nspec) {
            fprintf(fp, "\n");
            item_index = 0;
            use_fmt = specs[0];
        }
        item_index++;

        if constexpr (std::is_same_v<std::decay_t<decltype(val)>, f2c_integer>)
            fprintf(fp, use_fmt.c_str(), val);
        else if constexpr (std::is_same_v<std::decay_t<decltype(val)>, f2c_real>)
            fprintf(fp, use_fmt.c_str(), (double)val);
        else if constexpr (std::is_same_v<std::decay_t<decltype(val)>, f2c_double>)
            fprintf(fp, use_fmt.c_str(), val);
        else if constexpr (std::is_same_v<std::decay_t<decltype(val)>, const char*> ||
                           std::is_same_v<std::decay_t<decltype(val)>, char*>)
            fprintf(fp, use_fmt.c_str(), val);
        else if constexpr (is_f2c_string<std::decay_t<decltype(val)>>::value) {
            if (!use_fmt.empty() && use_fmt.back() == 's')
                fprintf(fp, "%.*s", (int)val.capacity(), val.data());
            else
                fprintf(fp, use_fmt.c_str(), val.data());
        }
        else
            fprintf(fp, use_fmt.c_str(), val);
    }

    // ── Write a single list-directed value ──
    void write_one_default(const auto& val) {
        if (!fp) return;
        constexpr bool is_char = std::is_same_v<std::decay_t<decltype(val)>, char> ||
                                 std::is_same_v<std::decay_t<decltype(val)>, const char*> ||
                                 std::is_same_v<std::decay_t<decltype(val)>, char*> ||
                                 is_f2c_string<std::decay_t<decltype(val)>>::value;
        if constexpr (is_char) {
            if (!first && prev_char)
                write_default_nospace_fp(fp, val);
            else
                write_default_fp(fp, val);
            prev_char = true;
        } else {
            write_default_fp(fp, val);
            prev_char = false;
        }
        first = false;
    }

    // ── operator, for implied-DO (formatted mode) ──
    template<typename F>
    write_builder& operator,(const implied_do<F>& ido) {
        if (!fp) return *this;
        if (is_unformatted) {
            ido.for_each([this](const auto& val) {
                fwrite(&val, sizeof(std::decay_t<decltype(val)>), 1, fp);
            });
        } else if (fmt) {
            ido.for_each([this](const auto& val) {
                write_one_fmt(val);
            });
        } else {
            // List-directed
            ido.for_each([this](const auto& val) {
                write_default_fp(fp, val);
            });
            prev_char = false;
            first = false;
        }
        return *this;
    }

    // ── operator, for regular values ──
    template<typename T>
    write_builder& operator,(const T& val) {
        if (!fp) return *this;
        if (is_unformatted) {
            fwrite(&val, sizeof(T), 1, fp);
        } else if (fmt) {
            write_one_fmt(val);
        } else {
            write_one_default(val);
        }
        return *this;
    }

    template<size_t N>
    write_builder& operator,(const char (&val)[N]) {
        if (!fp) return *this;
        if (is_unformatted) {
            fwrite(val, 1, N - 1, fp);
        } else if (fmt) {
            write_one_fmt(val);
        } else {
            write_one_default(val);
        }
        return *this;
    }

    template<typename T, size_t N>
    write_builder& operator,(const T (&arr)[N]) {
        for (size_t i = 0; i < N; ++i) {
            (*this), arr[i];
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
    ~write_builder() {
        if (!fp) return;
        if (is_unformatted) return;
        if (!fmt) {
            // List-directed: emit newline
            write_end_record_fp(fp);
        } else if (!advance_val || strcasecmp(advance_val, "NO") != 0) {
            // Formatted with ADVANCE='YES': emit newline
            fprintf(fp, "\n");
        }
        fflush(fp);
    }
};

// ── Factory functions ──────────────────────────────────────────

inline write_builder write(int unit) {
    return write_builder(units().get_fp(unit));
}

inline write_builder write(int unit, const char* fmt) {
    return write_builder(units().get_fp(unit), fmt);
}

// ── Unformatted WRITE helper ───────────────────────────────────
// Usage: f2c::write(10).unformatted(), val;
// The .unformatted() marks the builder; operator, writes binary.

inline void write_unformatted(int unit, const void* data, size_t size) {
    FILE* fp = units().get_fp(unit);
    if (fp) fwrite(data, 1, size, fp);
}

inline void read_unformatted(int unit, void* data, size_t size) {
    FILE* fp = units().get_fp(unit);
    if (fp) fread(data, 1, size, fp);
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

} // namespace f2c
