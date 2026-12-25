! gap_adopted_list_read_after_fmt — source: dftbplus/src/dftbp/type/oldskdata.F90 (TOldSKData_readsplinerep)
! Mixed build where native Fortran opens a sequential formatted unit with
! OPEN(NEWUNIT=...), and converted C++ rewinds, scans with formatted READ('(A)')
! until 'Spline', then executes list-directed READ(*) statements.
program main
  implicit none
  integer :: fd, ierr, ierr1, ierr2, iters, nint_val
  double precision :: cutoff, e1, e2
  character(len=64) :: line
  logical :: found

  call open_sk(fd)
  rewind(fd)

  found = .false.
  do iters = 1, 10
    read(fd, '(A)', iostat=ierr) line
    if (ierr /= 0) exit
    if (trim(line) == 'Spline') then
      found = .true.
      exit
    end if
  end do

  nint_val = -1
  cutoff = -1.0d0
  e1 = -1.0d0
  e2 = -1.0d0
  ierr1 = -1
  ierr2 = -1
  if (found) then
    read(fd, *, iostat=ierr1) nint_val, cutoff
    if (ierr1 == 0) then
      read(fd, *, iostat=ierr2) e1, e2
    end if
  end if

  close(fd, status='delete')

  if (found .and. ierr1 == 0 .and. ierr2 == 0 .and. nint_val == 48 &
      .and. abs(cutoff - 4.3d0) < 1.0d-9 &
      .and. abs(e1 - 2.15d0) < 1.0d-9 &
      .and. abs(e2 - 3.91d0) < 1.0d-9) then
    print '(A)', 'PASS'
  else
    print '(A,L1,A,I0,A,I0,A,F6.2,A,I0,A,F6.2,A,F6.2)', &
        'FAIL found=', found, ' ierr1=', ierr1, ' nint=', nint_val, &
        ' cutoff=', cutoff, ' ierr2=', ierr2, ' e1=', e1, ' e2=', e2
  end if
end program main
