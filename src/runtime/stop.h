// ═══════════════════════════════════════════════════════════════
// deepf2c runtime — STOP / PAUSE / ERROR STOP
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

// STOP with optional message and code
// Fortran: STOP 'error message'
// Fortran: STOP 123
[[noreturn]] inline void fortran_stop(const char* msg = nullptr, int code = 0) {
    if (msg && msg[0] != '\0') {
        fprintf(stderr, "STOP %s\n", msg);
    } else if (code != 0) {
        fprintf(stderr, "STOP %d\n", code);
    }
    fflush(stderr);
    fflush(stdout);
    std::exit(code);
}

[[noreturn]] inline void fortran_stop(int code) {
    fprintf(stderr, "STOP %d\n", code);
    fflush(stderr);
    fflush(stdout);
    std::exit(code);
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

[[noreturn]] inline void fortran_error_stop(int code) {
    fprintf(stderr, "ERROR STOP %d\n", code);
    fflush(stderr);
    fflush(stdout);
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

} // namespace f2c
