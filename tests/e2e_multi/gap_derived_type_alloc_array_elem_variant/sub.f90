! gap_derived_type_alloc_array_elem_variant — discriminating variant:
! the CONVERTED unit (sub.f90) itself ALLOCATEs, writes and DEALLOCATEs the
! ALLOCATABLE component of a derived type whose module stays native Fortran,
! while the native driver READS the component data through the descriptor.
! A proxy fix that only corrected the module-variable declaration (keeping
! the C++ struct's ALLOCATABLE member an f2c::arr) would still address
! P(2)%I at the wrong stride here; the authoritative fix (struct layout =
! Fortran compiler ABI: ALLOCATABLE member is the compiler descriptor
! f2c::fortran_array) must pass element writes AND cross-element strides.
!
! Note: the component DEALLOCATE stays in the converted unit (std::free
! paired with alforce's own allocation).  A native ifx DEALLOCATE of a
! alforce-allocated allocatable would need for_alloc_allocatable_handle
! (ifx's allocatable allocator registers an internal handle); gfortran's
! free accepts the raw pointer directly.  That allocator-level ABI is
! independent of this gap's layout root cause.
!
! Fortran:   PASS (P1_I=0 P2_I=42 P3_I=99, A1..A3=1,2,3)
! alforce:   FAIL before fix (descriptor corruption / wrong stride)
      SUBROUTINE SUB_WRITE
      USE M
      IMPLICIT NONE
      ALLOCATE(P(1)%A(3))
      P(1)%A(1) = 1.0D0
      P(1)%A(2) = 2.0D0
      P(1)%A(3) = 3.0D0
      P(2)%I = 42
      P(3)%I = 99
      END SUBROUTINE

      SUBROUTINE SUB_CLEAN
      USE M
      IMPLICIT NONE
      DEALLOCATE(P(1)%A)
      END SUBROUTINE
