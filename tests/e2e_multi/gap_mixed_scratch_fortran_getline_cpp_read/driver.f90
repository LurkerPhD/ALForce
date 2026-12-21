program driver
  use io_getline_mod, only : getline
  implicit none
  integer :: io, stat, idel, jdel, kdel, vrank, i, n
  real(8) :: energy1, tmp(2)
  character(len=:), allocatable :: line

  energy1 = 8.1210690831168408d-1
  open(newunit=io, status='scratch')

  write(io, '(a,t20,":",a,":",i0,":",*(i0:,","))') 'energy', 'real', 0
  write(io, '(3es24.16)') energy1
  write(io, '(a,t20,":",a,":",i0,":",*(i0:,","))') 'next', 'real', 1, 2
  write(io, '(3es24.16)') 1.5d0, 2.5d0
  rewind(io)

  ! 1st header via native Fortran getline (advance='no')
  call getline(io, line, stat)
  if (stat /= 0) then
    print '(a,i0)', 'GL1_ERR = ', stat
    error stop 1
  end if
  idel = scan(line, ':')
  jdel = scan(line(idel+1:), ':') + idel
  kdel = scan(line(jdel+1:), ':') + jdel
  read(line(jdel+1:kdel-1), *) vrank
  if (vrank /= 0 .or. trim(line(:idel-1)) /= 'energy') then
    print '(a,a)', 'BAD_HDR1 = ', line
    error stop 2
  end if

  ! 1st payload via C++ list-directed read
  n = max(vrank, 1)
  read(io, *) (tmp(i), i = 1, n)
  if (abs(tmp(1) - energy1) > 1.0d-12) then
    print '(a,es24.16)', 'BAD_VAL1 = ', tmp(1)
    error stop 3
  end if

  ! 2nd header via native Fortran getline (advance='no')
  call getline(io, line, stat)
  if (stat /= 0) then
    print '(a,i0)', 'GL2_ERR = ', stat
    error stop 4
  end if
  idel = scan(line, ':')
  if (idel <= 0 .or. trim(line(:idel-1)) /= 'next') then
    print '(a,a)', 'BAD_HDR2 = ', line
    error stop 5
  end if

  close(io)
  print '(a)', 'PASS'
end program driver
