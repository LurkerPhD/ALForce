! Native Fortran file opener (mirrors dftbp_common_file::openFile).
! Intentionally not inside a module so has_native_external_modules stays false.
subroutine open_sk(fd)
  implicit none
  integer, intent(out) :: fd

  open(newunit=fd, file='gap_adopted_list_read_after_fmt.dat', &
       status='replace', action='write', form='formatted')
  write(fd, '(A)') '0.02, 500, 2'
  write(fd, '(A)') 'line2'
  write(fd, '(A)') 'Spline'
  write(fd, '(A)') '48 4.3'
  write(fd, '(A)') '2.15 3.91'
  close(fd)

  open(newunit=fd, file='gap_adopted_list_read_after_fmt.dat', &
       status='old', action='read', form='formatted')
end subroutine open_sk
