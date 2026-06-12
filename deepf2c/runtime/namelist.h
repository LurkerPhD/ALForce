// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — NAMELIST helpers
//
// Fortran NAMELIST provides named-group I/O. This header
// implements write and read builders that match the Fortran
// namelist format.
// ═══════════════════════════════════════════════════════════════
#pragma once
#include "common.h"
#include "unit_manager.h"
#include <cstdio>
#include <cstring>
#include <string>
#include <cctype>
#include <type_traits>

namespace f2c {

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
        fprintf(fp, F2C_FMT_INTEGER, (f2c_integer)value);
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
        fprintf(fp, F2C_FMT_REAL, (f2c_real)value);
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
    f2c_integer error_code = 0;
    f2c_integer* iostat_ptr = nullptr;

    namelist_read_builder(FILE* f, const char* gname)
        : fp(f) {
        // Skip header line: &GROUP_NAME (may have leading spaces)
        char buf[4096];
        while (fgets(buf, sizeof(buf), fp)) {
            const char* p = buf;
            while (*p == ' ' || *p == '\t') p++;
            if (*p == '&') break;
        }
    }

    ~namelist_read_builder() {
        if (iostat_ptr) *iostat_ptr = error_code;
    }

    namelist_read_builder(const namelist_read_builder&) = delete;
    namelist_read_builder& operator=(const namelist_read_builder&) = delete;

    namelist_read_builder& iostat(f2c_integer& v) {
        iostat_ptr = &v;
        return *this;
    }

    // Helper: check if a line starts with '/' or '!' (trimming leading spaces)
    static bool _is_end_or_comment(const char* buf) {
        const char* p = buf;
        while (*p == ' ' || *p == '\t') p++;
        return *p == '/' || *p == '!';
    }

    // Integer read
    template<typename T,
        typename std::enable_if<std::is_integral<T>::value, int>::type = 0>
    namelist_read_builder& add(const char* varname, T& value) {
        if (error_code) return *this;
        std::string pattern = _make_pattern(varname);
        char buf[4096];
        while (fgets(buf, sizeof(buf), fp)) {
            if (_is_end_or_comment(buf)) break;
            char* eq = _find_pattern(buf, pattern);
            if (eq) {
                char* val_start = eq + pattern.size();
                while (*val_start == ' ' || *val_start == '\t') val_start++;
                char* comma = strchr(val_start, ',');
                if (comma) *comma = '\0';
                // Strip trailing space
                size_t len = strlen(val_start);
                while (len > 0 && (val_start[len-1] == ' ' || val_start[len-1] == '\t')) 
                    val_start[--len] = '\0';
                // Remove D exponent notation
                std::string cleaned = _clean_real(val_start);
                value = (T)std::atoll(cleaned.c_str());
                return *this;
            }
        }
        error_code = 1;
        return *this;
    }

    // Float/double read
    template<typename T,
        typename std::enable_if<std::is_floating_point<T>::value, int>::type = 0>
    namelist_read_builder& add(const char* varname, T& value) {
        if (error_code) return *this;
        std::string pattern = _make_pattern(varname);
        char buf[4096];
        while (fgets(buf, sizeof(buf), fp)) {
            if (_is_end_or_comment(buf)) break;
            char* eq = _find_pattern(buf, pattern);
            if (eq) {
                char* val_start = eq + pattern.size();
                while (*val_start == ' ' || *val_start == '\t') val_start++;
                char* comma = strchr(val_start, ',');
                if (comma) *comma = '\0';
                // Strip trailing space
                size_t len = strlen(val_start);
                while (len > 0 && (val_start[len-1] == ' ' || val_start[len-1] == '\t'))
                    val_start[--len] = '\0';
                std::string cleaned = _clean_real(val_start);
                value = (T)std::atof(cleaned.c_str());
                return *this;
            }
        }
        error_code = 2;
        return *this;
    }

    // fstring read (character variable)
    template<size_t N>
    namelist_read_builder& add(const char* varname, f2c::fstring<N>& value) {
        if (error_code) return *this;
        std::string pattern = _make_pattern(varname);
        char buf[4096];
        while (fgets(buf, sizeof(buf), fp)) {
            if (_is_end_or_comment(buf)) break;
            char* eq = _find_pattern(buf, pattern);
            if (eq) {
                char* val_start = eq + pattern.size();
                while (*val_start == ' ' || *val_start == '\t') val_start++;
                char* comma = strchr(val_start, ',');
                if (comma) *comma = '\0';
                // Strip trailing spaces
                size_t len = strlen(val_start);
                while (len > 0 && (val_start[len-1] == ' ' || val_start[len-1] == '\t'))
                    val_start[--len] = '\0';
                // Remove quotes if present
                std::string s = val_start;
                if (s.size() >= 2 && s.front() == '\'' && s.back() == '\'') {
                    s = s.substr(1, s.size() - 2);
                }
                value = s.c_str();
                return *this;
            }
        }
        error_code = 3;
        return *this;
    }

private:
    static std::string _make_pattern(const char* varname) {
        std::string p = varname;
        for (auto& c : p) c = toupper((unsigned char)c);
        return p + "=";
    }

    static char* _find_pattern(char* buf, const std::string& pattern) {
        // Search in original buffer
        char* eq = strstr(buf, pattern.c_str());
        if (eq) return eq;
        // Try uppercase
        static char upper_buf[4096];
        size_t i;
        for (i = 0; buf[i] && i < sizeof(upper_buf) - 1; i++)
            upper_buf[i] = toupper((unsigned char)buf[i]);
        upper_buf[i] = '\0';
        char* ueq = strstr(upper_buf, pattern.c_str());
        if (ueq) {
            // Translate back to original buffer position
            ptrdiff_t offset = ueq - upper_buf;
            return buf + offset;
        }
        return nullptr;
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
