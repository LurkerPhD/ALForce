! gap_write_ido_capture_char_array — WRITE implied-DO lambda captures a
! cross-file module CHARACTER array by value ([=]) → C++ compile error.
!
! Source:        benchmarks/MYSTRAN/Source/UTIL/WRITE_L1A.f90
! Production:    cycle UTIL/WRITE_L1A, failure BUILD_FAIL
! Build log:     build_mystran/bisect_logs/125.log
!
!   WRITE_L1A.cpp:1413:97: error: capture by copy of incomplete type
!   'f2c::fstring<1> []'
!     f2c::write(F2C_ABI_MODULE(iount1, l1a), "(1X,50A1)"),
!       f2c::ido(0, 49, [=](f2c_i4 i){ return comm[(i - 0)]; });
!
! Root cause: the Fortran source does
!     WRITE(L1A,103) (COMM(I),I=0,49)          ! 103 FORMAT(1X,50A1)
! where COMM is a module variable
!     CHARACTER(1*BYTE) :: COMM(0:49)
! declared in SCONTR.f03 (a different source file).  Cross-file module
! explicit-shape CHARACTER arrays are emitted as raw C arrays
!     extern f2c::fstring<1> F2C_ABI_MODULE(mod, comm)[];
! (Fortran ABI flat storage, src/cpp_ir/emitter.py _emit_header_global_vars),
! but the WRITE implied-DO lambda is emitted with a value capture
! (src/lowering/expr_hir.py _implied_do_lambda: capture="=" in WRITE
! context).  C++ forbids copying an array into a lambda capture → the
! generated subs.cpp fails to compile.  (The runtime helper documentation,
! src/runtime/f2c_implied_do.h, shows [&] — the READ context path also
! uses "&"; only the WRITE path uses "=".)
!
! Minimal repro: module GAP_MOD defines CHARACTER(1) :: COMM(0:49);
! subroutine GAP_SUB (separate file) imports it via USE GAP_MOD and
! writes it with an implied-DO.  Cross-file conversion makes subs.cpp
! emit f2c::ido(..., [=]{ return comm[(i - 0)]; }) where comm is a raw
! f2c::fstring<1>[] extern → BUILD_FAIL with the same g++ error.
!
! Fortran:   PASS (compiles and runs, prints the character sequence + PASS)
! alforce:   FAIL (BUILD_FAIL — capture by copy of incomplete type)
      MODULE GAP_MOD
        IMPLICIT NONE
        CHARACTER(1) :: COMM(0:49)
      END MODULE GAP_MOD
