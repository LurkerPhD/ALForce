! gap_slice_view_arr_add — external-module ALLOCATABLE array slice added to a
! local automatic-array slice.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG4/CALC_K6ROT.f90 (prod cycle:
! EMG4/CALC_K6ROT, Failure: BUILD_FAIL)
!   USE MODEL_STUF, ONLY : ..., KE
!   ...
!   REAL(DOUBLE) :: KROT(6*ELGP, 6*ELGP)
!   KE(1:6*ELGP, 1:6*ELGP) = KE(1:6*ELGP, 1:6*ELGP) + KROT(1:6*ELGP, 1:6*ELGP)
!
! Root cause: the two slice operands lower to different C++ runtime types.
! KE is a USE-imported deferred-shape module array → fortran_array, whose
! .slice() returns a non-owning slice_view<R>.  KROT is a local automatic
! array → f2c::arr, whose .slice() returns an owning arr copy.  The mixed
! expression slice_view<R> + arr<T> falls through the scalar-only template
! operator+(const slice_view&, S) and instantiates S = arr<double> →
! `static_cast<T>(s)` from f2c::arr to double is invalid → g++ error:
!   fortran_descriptor.h:284:33: error: invalid 'static_cast' from type
!     'f2c::arr<double, 1>' to type 'double'
! (CALC_K6ROT.cpp:106, identical error).
!
! Fortran:   PASS (compiles and runs, prints 2.0 2.0 2.0)
! deepf2c:   FAIL (BUILD_FAIL — sub.cpp compile error, same as CALC_K6ROT.cpp)
module gap_slice_mod
  implicit none
  real(8), allocatable :: ke(:,:)
end module gap_slice_mod
