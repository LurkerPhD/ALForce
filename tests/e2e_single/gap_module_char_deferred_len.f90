! Module-level deferred-length allocatable character allocated via
!   ALLOCATE(CHARACTER(LEN(x)) :: var)
! Source: benchmarks/MYSTRAN/Source/UTIL/COUNTER_INIT.f90 (stem COUNTER_INIT,
!   cycle failure mode: BUILD_FAIL) — COUNTER_PREFIX is a module variable
!   CHARACTER(:), ALLOCATABLE declared in Modules/SCONTR.f03.
! Root cause: deepf2c lowers a module-level CHARACTER(:), ALLOCATABLE to a
!   fixed-length f2c::fstring<1> (unlike a local one, which becomes
!   fstring_dyn), so the ALLOCATE(...) lowering `var.resize(f2c::len(x))`
!   fails to compile: 'class f2c::fstring<1>' has no member named 'resize'.
MODULE GAP_MOD
   IMPLICIT NONE
   CHARACTER(:), ALLOCATABLE :: PREF
END MODULE GAP_MOD

SUBROUTINE INIT(P)
   USE GAP_MOD, ONLY: PREF
   IMPLICIT NONE
   CHARACTER(LEN=*), INTENT(IN) :: P
   ALLOCATE(CHARACTER(LEN(P)) :: PREF)
   PREF = P
END SUBROUTINE INIT

PROGRAM GAP_MODULE_CHAR_DEFERRED_LEN
   USE GAP_MOD, ONLY: PREF
   IMPLICIT NONE
   CALL INIT('HELLO')
   WRITE(*,*) LEN(PREF), TRIM(PREF)
END PROGRAM GAP_MODULE_CHAR_DEFERRED_LEN
