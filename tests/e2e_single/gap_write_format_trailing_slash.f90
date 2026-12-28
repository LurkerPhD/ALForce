! ------------------------------------------------------------------------
! Source: openfast modules/openfast-library/src/FAST_ModGlue.f90
!   write (Un, '(/,A)')   'Linearized model: '//trim(...)
!   write (Un, '(1X,A,/)') trim(...)
!   write (Un, '(A,/)')    trim(...)
!   write (Un, '(/,A,/)') 'Jacobian matrices:'
!   write (Un, '(/,A,/)') 'Linearized state matrices:'
!
! Failure: Damped_Beam_Rotated fails with "different line counts" in
!   .1.lin (2202 vs 2206), .1.BD1.lin (2153 vs 2157), .1.ED.lin (473 vs 477).
!   Exactly 4 blank lines are missing in each file (every trailing '/').
!
! Root cause: src/alforce/runtime/write.h unconditionally strips trailing
!   '\n' from fortran_format_to_printf(fmt) in FmtWriter (and in the
!   no-data literal path), dropping real trailing '/' record breaks
!   instead of only synthetic newlines.
! ------------------------------------------------------------------------
program gap_write_format_trailing_slash
  implicit none
  character(len=40) :: line
  integer :: n, ios

  open(unit=10, status='scratch')
  write(10, '(/,A)') 'H1'
  write(10, '(1X,A,/)') 'H2'
  write(10, '(A,/)') 'H3'
  write(10, '(A)') 'S1'
  write(10, '(/,A,/)') 'J1'
  write(10, '(A)') 'M1'
  write(10, '(/,A,/)') 'L1'
  write(10, '(A)') 'D1'
  rewind(10)

  n = 0
  do
    read(10, '(A)', iostat=ios) line
    if (ios /= 0) exit
    n = n + 1
    write(*, '(I2,A,A,A)') n, ': [', trim(line), ']'
  end do
  close(10)
  write(*, '(A,I0)') 'COUNT=', n
end program gap_write_format_trailing_slash
