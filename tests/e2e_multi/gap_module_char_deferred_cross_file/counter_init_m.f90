! gap_module_char_deferred_cross_file — SUBROUTINE COUNTER_INIT_M equivalent
! (MYSTRAN UTIL/COUNTER_INIT.f90): consumes the module-level deferred-length
! allocatable character COUNTER_PREFIX via USE and allocates it at runtime:
!
!   ALLOCATE(CHARACTER(LEN(PREFIX)) :: COUNTER_PREFIX)
!   COUNTER_PREFIX = PREFIX
!
! When converted to C++ (counter_init_m.cpp) this becomes
!   counter_prefix.resize(f2c::len(prefix));
!   counter_prefix = prefix;
! but COUNTER_PREFIX's type is lowered to f2c::fstring<1> (see scontr_m.f90
! header), and f2c::fstring<1> has no resize member -> C++ build fails.
SUBROUTINE COUNTER_INIT_M(PREFIX)
   USE SCONTR_M, ONLY: COUNTER_PREFIX
   IMPLICIT NONE
   CHARACTER(LEN=*), INTENT(IN) :: PREFIX
   ALLOCATE(CHARACTER(LEN(PREFIX)) :: COUNTER_PREFIX)
   COUNTER_PREFIX = PREFIX
END SUBROUTINE COUNTER_INIT_M
