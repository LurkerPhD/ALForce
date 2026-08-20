! gap_module_char_mixed_dealloc — SUBROUTINE COUNTER_INIT_M equivalent of
! MYSTRAN UTIL/COUNTER_INIT.f90: consumes the module-level deferred-length
! allocatable character COUNTER_PREFIX via USE and allocates it at runtime:
!
!   ALLOCATE(CHARACTER(LEN(PREFIX)) :: COUNTER_PREFIX)
!   COUNTER_PREFIX = PREFIX
!
! When converted to C++ (counter_init_m.cpp) this becomes
!   counter_prefix.resize(f2c::len(prefix));
!   counter_prefix = prefix;
! on the extern module variable `__scontr_m_MOD_counter_prefix`, which in
! the mixed build is a native gfortran descriptor (scontr_m.f90 stays
! Fortran) — the C++ fstring_dyn/std::string interpretation of that memory
! is only layout-compatible until the native side DEALLOCATEs it.
SUBROUTINE COUNTER_INIT_M(PREFIX)
   USE SCONTR_M, ONLY: COUNTER_PREFIX
   IMPLICIT NONE
   CHARACTER(LEN=*), INTENT(IN) :: PREFIX
   ALLOCATE(CHARACTER(LEN(PREFIX)) :: COUNTER_PREFIX)
   COUNTER_PREFIX = PREFIX
END SUBROUTINE COUNTER_INIT_M
