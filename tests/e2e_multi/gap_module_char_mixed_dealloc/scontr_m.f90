! gap_module_char_mixed_dealloc — mixed-build ABI conflict on a module-level
! deferred-length ALLOCATABLE CHARACTER shared between a C++-converted
! subroutine and a native-Fortran DEALLOCATE.
!
! Mirrors MYSTRAN: Modules/SCONTR.f03 (CHARACTER(:), ALLOCATABLE ::
! COUNTER_PREFIX, native Fortran), UTIL/COUNTER_INIT.f90 (converted to C++,
! ALLOCATE(CHARACTER(LEN(PREFIX)) :: COUNTER_PREFIX) lowers to
! counter_prefix.resize(len(prefix)) on f2c::fstring_dyn), and
! UTIL/COUNTER_PROGRESS.f90 (native Fortran, DEALLOCATE(COUNTER_PREFIX)).
!
! Sequence (driver):
!   1) COUNTER_INIT_M('HELLO')  -> C++ writes fstring_dyn(std::string) layout
!      over the gfortran descriptor; the first 16 bytes coincide so the
!      native side reads it correctly.
!   2) DEALLOC_PREFIX()         -> native Fortran DEALLOCATE resets the
!      gfortran descriptor fields, corrupting the std::string internals.
!   3) COUNTER_INIT_M('WORLD')  -> C++ resize() reads the corrupted length
!      -> std::length_error / SIGSEGV -> abort.
!
! Fortran:   PASS (prints OK LEN= 5 PREFIX=WORLD, exit 0)
! deepf2c:   FAIL (mixed C++ exe crashes in counter_init_m.cpp resize)
MODULE SCONTR_M
   IMPLICIT NONE
   CHARACTER(:), ALLOCATABLE :: COUNTER_PREFIX
END MODULE SCONTR_M
