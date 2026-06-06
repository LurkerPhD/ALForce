! NAMELIST (F90 form)
program test_namelist_f90
  implicit none
  integer :: n_iter
  real :: tolerance, x, y
  character(len=20) :: method
  namelist /input/ n_iter, tolerance, method, x, y
  integer :: iunit, ios

  ! Set defaults
  n_iter = 100
  tolerance = 1.0e-6
  method = 'newton'
  x = 1.0
  y = 2.0

  ! Write namelist to file
  open(newunit=iunit, file='fable_tmp_nml90_test', status='replace')
  write(iunit, nml=input)
  close(iunit)

  ! Reset values
  n_iter = 0
  tolerance = 0.0
  method = ''
  x = 0.0
  y = 0.0

  ! Read namelist back
  open(newunit=iunit, file='fable_tmp_nml90_test', status='old')
  read(iunit, nml=input, iostat=ios)
  close(iunit)

  write(6, '(i5, e12.4, 1x, a)') n_iter, tolerance, trim(method)
  write(6, '(2f6.2)') x, y
  write(6, '(a, i3)') 'IOSTAT: ', ios
end program test_namelist_f90
