// Assertions for the runtime-header probes (tests/runtime/*.cpp).
//
// The probe is the test: it includes a runtime header, exercises it, and
// returns rt_check::done().  ctest judges the exit status — 0 passes, anything
// else fails — so no recorded output and no comparison step are involved.
//
// Deliberately NOT <cassert>.  The suite is built with optimisation on, and
// assert() compiles away under NDEBUG; a check that vanishes reports PASS,
// which is worse than no check at all.  These always run, and they
// accumulate, so one run names every failure instead of stopping at the
// first.
//
// Usage:
//
//     #include "check.h"
//
//     int main() {
//         CHECK_EQ(f2c::maxval(empty), -huge);
//         CHECK(a.capacity() == 0);
//         return rt_check::done();
//     }
#pragma once

#include <cstdio>
#include <string>

namespace rt_check {

inline int& failures() {
    static int n = 0;
    return n;
}

// How many checks RAN (pass or fail).  Kept because "no failures" and "no
// checks" are indistinguishable from the exit status alone: a probe whose
// body was emptied reports PASS, which is worse than no probe at all.  The
// same reasoning as refusing an empty-output diff as equality.
inline int& checks() {
    static int n = 0;
    return n;
}

// Rendered on failure only.  The overloads cover what a runtime probe
// actually compares against; anything else falls back to std::to_string,
// which fails to compile in the one probe that tries to print it — a
// compile error there, not a silently unreadable message.
inline std::string show(double v) {
    char b[64];
    std::snprintf(b, sizeof b, "%.17g", v);
    return b;
}
inline std::string show(float v) { return show(static_cast<double>(v)); }
inline std::string show(bool v) { return v ? "true" : "false"; }
inline std::string show(const char* v) {
    return v ? std::string("\"") + v + "\"" : std::string("null");
}
inline std::string show(const std::string& v) { return "\"" + v + "\""; }
template <typename T>
inline std::string show(const T& v) { return std::to_string(v); }

inline void report(const char* file, int line, const char* what, bool ok) {
    ++checks();
    if (ok) return;
    std::fprintf(stderr, "CHECK FAILED %s:%d: %s\n", file, line, what);
    ++failures();
}

template <typename A, typename B>
inline void report_eq(const char* file, int line, const char* what,
                      const A& got, const B& want) {
    ++checks();
    if (got == want) return;
    std::fprintf(stderr, "CHECK FAILED %s:%d: %s\n", file, line, what);
    std::fprintf(stderr, "    got  %s\n", show(got).c_str());
    std::fprintf(stderr, "    want %s\n", show(want).c_str());
    ++failures();
}

inline int done() {
    std::fprintf(stderr, "[%d checks, %d failures]\n", checks(), failures());
    // A probe that ran nothing FAILS: its exit status would otherwise be
    // the same as an all-passing one.
    return (failures() == 0 && checks() > 0) ? 0 : 1;
}

}  // namespace rt_check

#define CHECK(cond) ::rt_check::report(__FILE__, __LINE__, #cond, (cond))

#define CHECK_EQ(got, want)                                          \
    do {                                                             \
        const auto& _g = (got);                                      \
        const auto& _w = (want);                                     \
        ::rt_check::report_eq(__FILE__, __LINE__, #got " == " #want, \
                              _g, _w);                               \
    } while (0)
