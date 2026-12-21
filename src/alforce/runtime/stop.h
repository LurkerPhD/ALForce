// ═══════════════════════════════════════════════════════════════
// alforce runtime — STOP / PAUSE / ERROR STOP
//
// Fortran STOP/PAUSE semantics differ from C exit/abort:
//   - STOP 'msg' prints the message + exit code to stderr
//   - STOP with integer code returns that code
//   - PAUSE 'msg' is interactive: prints message, waits for Enter
//   - ERROR STOP (F2008) is like STOP but more severe
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <string>

namespace f2c {

// ── STOP ────────────────────────────────────────────────────────

// STOP with integer code.
// gfortran: prints "STOP n\n" to stderr, exits with code n.
// ifort:    prints "n\n" to stderr (no "STOP" prefix), exits with code n.
// Bare STOP (no code, no message) — silent exit with code 0.
[[noreturn]] inline void stop() {
    std::exit(0);
}

[[noreturn]] inline void stop(int code) {
#if defined(F2C_COMPILER_GFORTRAN)
    fprintf(stderr, "STOP %d\n", code);
#else
    fprintf(stderr, "%d\n", code);
#endif
    fflush(stderr);
    fflush(stdout);
    std::exit(code);
}

// STOP with string message.
// gfortran: prints "STOP msg\n" to stderr, exits with code 0.
// ifort:    prints "msg\n" to stderr (no "STOP" prefix), exits with code 0.
[[noreturn]] inline void stop(const char* msg) {
#if defined(F2C_COMPILER_GFORTRAN)
    fprintf(stderr, "STOP %s\n", msg);
#else
    fprintf(stderr, "%s\n", msg);
#endif
    fflush(stderr);
    fflush(stdout);
    std::exit(0);
}

// STOP with owning/computed string message (concatenation, TRIM, substring, ...).
// Mirrors common.h's fstring_view overload: print by length and exit 0.
[[noreturn]] inline void stop(const std::string& msg) {
    fprintf(stderr,
#if defined(F2C_COMPILER_GFORTRAN)
            "STOP %.*s\n",
#else
            "%.*s\n",
#endif
            static_cast<int>(msg.size()), msg.data());
    fflush(stderr);
    fflush(stdout);
    std::exit(0);
}

// ── ERROR STOP (F2008) ──────────────────────────────────────────

[[noreturn]] inline void fortran_error_stop(const char* msg = nullptr, int code = 1) {
    if (msg && msg[0] != '\0') {
        fprintf(stderr, "ERROR STOP %s\n", msg);
    } else {
        fprintf(stderr, "ERROR STOP %d\n", code);
    }
    fflush(stderr);
    fflush(stdout);
    std::abort();  // ERROR STOP uses abort, not exit
}

// ERROR STOP with owning/computed string message (concatenation, TRIM, substring, ...).
// Mirrors common.h's fstring_view overload: print by length and abort.
[[noreturn]] inline void fortran_error_stop(const std::string& msg) {
    fprintf(stderr, "ERROR STOP %.*s\n",
            static_cast<int>(msg.size()), msg.data());
    fflush(stderr);
    fflush(stdout);
    std::abort();
}

[[noreturn]] inline void fortran_error_stop(int code) {
    fprintf(stderr, "ERROR STOP %d\n", code);
    fflush(stderr);
    fflush(stdout);
    std::abort();
}

// ── ABORT ───────────────────────────────────────────────────────

// ABORT — the gfortran/g77 extension intrinsic SUBROUTINE: terminates the
// program abnormally.  gfortran serves it from `_gfortran_abort`, which
// raises SIGABRT after the runtime prints its own backtrace; the backtrace
// is a diagnostic of that runtime, not part of the contract, so this entry
// reproduces the observable behaviour (abnormal termination, shell exit
// status 134) with std::abort().
//
// A CALL to a name this table does not carry falls through to the
// external-procedure path, which emitted `abort_` — a symbol defined
// nowhere (gcc-15 gfortran.dg / pr81509_1.f90, dollar_edit_descriptor_4.f90).
[[noreturn]] inline void abort() {
    std::abort();
}

// ── PAUSE ───────────────────────────────────────────────────────

// PAUSE is interactive: prints message, waits for user to press Enter.
// Fortran: PAUSE 'checkpoint A'
// Fortran: PAUSE 42
inline void fortran_pause(const char* msg = nullptr) {
    if (msg && msg[0] != '\0') {
        fprintf(stdout, "PAUSE %s\n", msg);
    } else {
        fprintf(stdout, "PAUSE\n");
    }
    fprintf(stdout, "To resume execution, type go.  Other input will terminate the job.\n");
    fflush(stdout);

    char buf[256] = {};
    if (fgets(buf, sizeof(buf), stdin)) {
        size_t len = strlen(buf);
        while (len > 0 && (buf[len-1] == '\n' || buf[len-1] == '\r')) buf[--len] = '\0';
        if (strcmp(buf, "go") != 0 && strcmp(buf, "") != 0) {
            std::exit(0);
        }
    }
}

inline void fortran_pause(int code) {
    fprintf(stderr, "PAUSE %d\n", code);
    fprintf(stderr, "Press Enter to continue...\n");
    fflush(stderr);

    int c;
    while ((c = getchar()) != '\n' && c != EOF) {
        // consume input
    }
    (void)c; // suppress unused warning
}

// ── Runtime I/O error (not a STOP statement) ────────────────────

// A READ/WRITE that cannot be satisfied and has NO handler terminates the
// program, exactly as the native compiler does for the same shape:
//
//   Fortran runtime error: End of file      (gfortran, exit status 2)
//                                           (ifort,    exit status 24)
//
// Distinct from both `f2c::stop` (a STOP statement, exit 0) and
// `fortran_error_stop` (an ERROR STOP statement, SIGABRT): this is the
// runtime's own diagnostic, and its exit status is the native compiler's.
// ifort's is 24 (measured: an unterminated list-directed READ against
// libifcore gives 24, not 2), so the generated program's exit status
// matches the reference build it is diffed against.
[[noreturn]] inline void runtime_error(const char* msg) {
#if defined(F2C_COMPILER_GFORTRAN)
    fprintf(stderr, "\nFortran runtime error: %s\n", msg);
    fflush(stderr);
    fflush(stdout);
    std::exit(2);
#else
    fprintf(stderr, "%s\n", msg);
    fflush(stderr);
    fflush(stdout);
    std::exit(24);
#endif
}

} // namespace f2c

#include "f2c_call_helpers.h"
