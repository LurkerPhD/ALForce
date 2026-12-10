! gap_derived_deferred_char_component_layout — module defining a derived type
! whose FIRST component is a deferred-length ALLOCATABLE CHARACTER and whose
! SECOND component is a scalar INTEGER.
!
! Mirror of the fftpack test-drive module (benchmark/025-fftpack): TYPE
! TESTSUITE_TYPE in build/_deps/test-drive-src/src/testdrive.F90 is
!
!   type :: testsuite_type
!     character(len=:), allocatable :: name
!     procedure(collect_interface), pointer, nopass :: collect => null()
!   end type
!
! For a derived type containing a deferred-length allocatable character
! component, gfortran does NOT store the {len,data} pair inline at the
! component's declared position.  It stores the DATA pointer inline in field
! order and hoists the LENGTH to a hidden trailing field at the end of the
! record (measured on gfortran 13.3, both -O0 and -O2):
!
!   type :: suite_t; character(len=:), allocatable :: name; integer :: id; end type
!   gfortran: { data@0, id@8, len@16 }   sizeof=24
!
! alforce emits the component as f2c::fortran_char = { len@0, data@8 } inline
! at the declared position, so the generated C++ struct is:
!
!   alforce:  { len@0, data@8, id@16 }   sizeof=24
!
! The two agree on sizeof (24) but DISAGREE on the integer's offset (8 vs 16).
! In the production fftpack run the same disagreement made the converted
! main.cpp read testsuite_type%collect (a procedure pointer at gfortran
! offset 8) out of the C++ struct's `data` slot at offset 8, and 0x5 (the
! length of "check") was called as a function -> SEGFAULT on every ctest case.
!
! The array SUITES(:) is allocated by the native main program, so each
! element is a gfortran record; the converted setter writes into it.

      MODULE GAP_DT_CHAR_MOD

      IMPLICIT NONE

      TYPE NAMED_SUITE_T
         CHARACTER(LEN=:), ALLOCATABLE :: NAME
         INTEGER                       :: ID = 0
      END TYPE NAMED_SUITE_T

      TYPE(NAMED_SUITE_T), ALLOCATABLE :: SUITES(:)

      END MODULE GAP_DT_CHAR_MOD
