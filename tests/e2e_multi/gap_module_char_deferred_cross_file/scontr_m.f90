! gap_module_char_deferred_cross_file — MODULE SCONTR_M equivalent
! (MYSTRAN Modules/SCONTR.f03): a module-level deferred-length
! allocatable character:
!
!   CHARACTER(:), ALLOCATABLE :: COUNTER_PREFIX
!
! The variable is defined in its own module file and USEd from another
! file (counter_init_m.f90), mirroring the production MYSTRAN layout
! where Modules/SCONTR.f03 declares COUNTER_PREFIX and
! UTIL/COUNTER_INIT.f90 consumes it via USE.
!
! Root cause: deepf2c lowers a module-level CHARACTER(:), ALLOCATABLE to a
! fixed-length f2c::fstring<1> (the deferred flag is lost on the module
! variable path), so the consumer's ALLOCATE(...) lowering
! `counter_prefix.resize(f2c::len(prefix))` fails to compile:
! 'class f2c::fstring<1>' has no member named 'resize'.
MODULE SCONTR_M
   IMPLICIT NONE
   CHARACTER(:), ALLOCATABLE :: COUNTER_PREFIX
END MODULE SCONTR_M
