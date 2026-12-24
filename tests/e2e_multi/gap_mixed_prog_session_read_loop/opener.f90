! Native Fortran file opener (mirrors dftbp_common_file::openFile).
! Intentionally not inside a module so has_native_external_modules stays false.
subroutine open_sk(fd)
  implicit none
  integer, intent(out) :: fd

  fd = 20
  open(unit=fd, file='gap_mixed_prog_session_read_loop.dat', &
       status='replace', action='write', form='formatted')
  write(fd, '(A)') 'line1'
  write(fd, '(A)') 'line2'
  write(fd, '(A)') 'RangeSep'
  close(fd)

  open(unit=fd, file='gap_mixed_prog_session_read_loop.dat', &
       status='old', action='read', form='formatted')
end subroutine open_sk
