// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — NAMELIST helpers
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
                     || (*p >= '0' && *p <= '9') || *p == '_'))
                break;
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
        _subs subs;
        char buf[4096];
        while (fgets(buf, sizeof(buf), fp)) {
            if (_is_end_or_comment(buf)) break;
            char* v = _find_assign(buf, varname, subs);
            if (v) {
                value = (T)std::atoll(_clean_real(_token(v).c_str()).c_str());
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
        _subs subs;
        char buf[4096];
        while (fgets(buf, sizeof(buf), fp)) {
            if (_is_end_or_comment(buf)) break;
            char* v = _find_assign(buf, varname, subs);
            if (v) {
                value = (T)std::atof(_clean_real(_token(v).c_str()).c_str());
                return *this;
            }
        }
        error_code = 2;
        return *this;
    }

    // fstring read (character scalar)
    template<size_t N>
    namelist_read_builder& add(const char* varname, f2c::fstring<N>& value) {
        if (error_code) return *this;
        _subs subs;
        char buf[4096];
        while (fgets(buf, sizeof(buf), fp)) {
            if (_is_end_or_comment(buf)) break;
            char* v = _find_assign(buf, varname, subs);
            if (v) {
                value = _unquote(_token(v)).c_str();
                return *this;
            }
        }
        error_code = 3;
        return *this;
    }

    // CHARACTER ARRAY — `namelist /funits/ ftn` with
    // `character(len=80), dimension(11:21) :: ftn`, and
    // `namelist /sdsnfiles/ sof` with `dimension(10)`.  The emitter writes
    // each as a single `add("ftn", ftn)` / `add("sof", sof)`.
    //
    // Two spellings reach here, and the corpus's own deck
    // (`benchmarks/NASTRAN-95/bin/nastran.nml`) uses the FIRST:
    //
    //   ftn(11) = 'NONE'      one element per line, with the subscript
    //   ftn = 'a','b','c'     a comma-separated run, or `3*'x'` with a repeat
    //
    // A subscripted element fills exactly the element it names; an
    // unsubscripted run fills from the array's own first element.  Both
    // honor the lower bound: `dimension(11:21)` stores element 11 in slot 0,
    // so `ftn(11)` reads back what the deck's `ftn(11) = ...` wrote.
    //
    // Reading the whole run, not just the first value, matters for the run
    // spelling: stopping at one element would leave the rest of the line
    // unconsumed, and a later `add` could then match against this one's
    // leftovers.
    template<size_t N>
    namelist_read_builder& add(const char* varname, f2c::arr<f2c::fstring<N>>& value) {
        if (error_code) return *this;
        bool any = false;
        _subs subs;
        char buf[4096];
        while (fgets(buf, sizeof(buf), fp)) {
            if (_is_end_or_comment(buf)) break;
            char* v = _find_assign(buf, varname, subs);
            if (!v) continue;
            any = true;
            if (subs.n >= 1) {
                // One named element: Fortran index -> storage slot.
                int slot = subs.idx[0] - value.lbound(0);
                if (slot >= 0 && slot < value.size())
                    value.flat_elem(slot) = _unquote(_token(v)).c_str();
                continue;               // more subscripted lines may follow
            }
            // Unsubscripted: a run that fills the whole array.
            char* p = v;
            int i = 0;
            while (i < value.size()) {
                while (*p == ' ' || *p == '\t' || *p == ',') p++;
                if (*p == '\0' || *p == '\n' || *p == '!' || *p == '/') break;
                // A repeat count, `k*value`, expands to k elements.
                int repeat = 1;
                char* q = p;
                if (*q >= '0' && *q <= '9') {
                    int n = 0;
                    while (*q >= '0' && *q <= '9') n = n * 10 + (*q++ - '0');
                    if (*q == '*') { repeat = n; p = q + 1; }
                }
                std::string s;
                if (*p == '\'' || *p == '"') {
                    char quote = *p++;
                    char* end = strchr(p, quote);
                    if (!end) break;
                    s.assign(p, end - p);
                    p = end + 1;
                } else {
                    char* end = p;
                    while (*end && *end != ',' && *end != '\n'
                           && *end != '!' && *end != '/') end++;
                    char* e = end;
                    while (e > p && (e[-1] == ' ' || e[-1] == '\t')) e--;
                    s.assign(p, e - p);
                    p = end;
                }
                for (int r = 0; r < repeat && i < value.size(); ++r, ++i)
                    value.flat_elem(i) = s.c_str();
            }
            break;                      // a whole-array run is the assignment
        }
        if (!any) error_code = 3;
        return *this;
    }

private:
    // Subscripts on one assignment's target: `ftn(11) = ...` records 11.
    // Up to 7, Fortran's rank limit.
    struct _subs {
        int n = 0;
        int idx[7] = {0};
    };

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
                    if (_is_digit(*q)) {
                        int v = 0;
                        while (_is_digit(*q)) v = v * 10 + (*q++ - '0');
                        subs.idx[subs.n++] = v;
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
