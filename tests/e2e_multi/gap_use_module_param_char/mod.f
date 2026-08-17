C     gap_use_module_param_char - source: benchmarks/MYSTRAN/Source/LK4/DSBAND_PREFAC.f
C     production cycle: LK4/DSBAND_PREFAC   failure: BUILD_FAIL
C
C     Root cause: deepf2c mishandles USE-imported module PARAMETER
C     constants.  DSBAND_PREFAC.f does
C       USE ARPACK_LANCZOS_EIG, ONLY : dsaupd, dseupd, cr13_a
C     where cr13_a is a module PARAMETER
C       character(1*byte), parameter :: cr13_a = char(13)
C     The generated DSBAND_PREFAC.cpp emits a bare identifier cr13_a
C     (no F2C_ABI_MODULE prefix, no declaration), and the module header
C     ARPACK_LANCZOS_EIG.h does not export PARAMETER constants either
C     (plain module variables like modnam1/logfil DO get extern
C     declarations; PARAMETERs do not).  g++ fails with:
C       'cr13_a' was not declared in this scope
C
C     Minimal repro: module GAP_MOD defines
C       CHARACTER(LEN=1), PARAMETER :: CR13 = CHAR(13)
C     and subroutine GAP_SUB imports it via USE GAP_MOD, ONLY: CR13.
C     After cross-file conversion subs.cpp references bare `cr13` with no
C     declaration -> compile error.
C
C     Fortran:   PASS (compiles and runs, prints PASS)
C     deepf2c:   FAIL (BUILD_FAIL - 'cr13' was not declared in this scope)
C
      MODULE GAP_MOD
        IMPLICIT NONE
        CHARACTER(LEN=1), PARAMETER :: CR13 = CHAR(13)
      END MODULE GAP_MOD
