! gap_mixed_prog_session_read_loop — source: dftbplus/src/dftbp/type/oldskdata.F90 (parseHybridXcTag)
! Mixed build where PROGRAM unit is converted without F2C_MIXED_BUILD while
! native Fortran opens the sequential file unit (linked with -lgfortran).
program main
  implicit none
  integer :: fd, ierr, iters
  character(len=64) :: line
  logical :: found

  call open_sk(fd)
  rewind(fd)

  found = .false.
  do iters = 1, 10
    read(fd, '(A)', iostat=ierr) line
    if (ierr /= 0) exit
    if (trim(line) == 'RangeSep') then
      found = .true.
      exit
    end if
  end do

  close(fd, status='delete')

  if (found .and. iters == 3) then
    print '(A)', 'PASS'
  else
    print '(A,L1,A,I0,A,A)', 'FAIL found=', found, ' iters=', iters, ' line=', trim(line)
  end if
end program main
