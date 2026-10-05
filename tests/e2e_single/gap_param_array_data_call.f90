! gap_param_array_data_call — INTEGER PARAMETER array constant passed as an
! actual argument to a subroutine with an adjustable-array dummy. Lowering
! emits the PARAMETER array as a file-static native C array
! (static f2c_i4 idx[4] = {...}) but the call site wraps the actual argument
! with .data() (the f2c::arr API) → g++ build error:
!   error: request for member 'data' in 'idx', which is of non-class type
!   'f2c_i4 [4]' {aka 'int [4]'}
!
! Source: MYSTRAN EMG/EMG6/BMQMEM.f90
! (INTEGER(LONG), PARAMETER :: ID1(8) = (/1,2,7,8,13,14,19,20/)
!   ... CALL BCHECK_2D(BM, 'M', ID1, 3, 8, 4, XB, XL, BW)  ! ID(NCOLB) adjustable)
!
! Fortran:   PASS (prints the 4 parameter values)
! alforce:   FAIL (C++ build — .data() on native C array)
program gap_param_array_data_call
  implicit none
  integer, parameter :: idx(4) = (/2, 3, 5, 7/)
  call show(idx, 4)
end program gap_param_array_data_call

subroutine show(id, n)
  implicit none
  integer :: n
  integer :: id(n)
  write(*, '(4I3)') id
end subroutine show
