! gap_module_array_scalar_assign — converted unit.
!
! Source: benchmarks/MYSTRAN/Source/EMG/EMG1/ELMDAT2.f90
!   USE MODEL_STUF, ONLY: DT, PRESS   (REAL(DOUBLE), ALLOCATABLE :: DT(:,:), PRESS(:,:))
!   DT = ZERO   ;   PRESS = ZERO
! Prod cycle: EMG1/ELMDAT2  Failure: BUILD_FAIL
!   error: no match for 'operator=' (operand types are
!   'f2c::fortran_array<double, 2>' and 'double')
!
! Root cause: lowering a whole-array assignment `arr = scalar` where `arr` is
! a USE-imported external-module ALLOCATABLE array emits a bare
! `F2C_ABI_MODULE(mod, arr) = <scalar>` instead of a contiguous fill.  The
! external array is a Fortran descriptor (fortran_array<double,2>) which has
! no `operator=(double)`, so g++ rejects it.
subroutine fill_arrays()
  use gap_array_mod, only: dt, press
  implicit none
  dt = 0.0d0
  press = 0.0d0
  dt(1,1) = 1.5d0
  press(1,1) = 2.5d0
  if (dt(1,1) == 1.5d0 .and. press(1,1) == 2.5d0) then
    write(6,'(a)') 'PASS'
  else
    write(6,'(a)') 'FAIL'
  endif
end subroutine fill_arrays
