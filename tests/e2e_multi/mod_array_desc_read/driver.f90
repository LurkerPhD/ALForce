! mod_array_desc_read — native Fortran entry point.  Sets the module arrays,
! calls the converted subroutine sub_read (which reads descending sections of
! the external-module arrays), then self-checks and prints the values.  The
! C++ executable (driver.f90 + mod.f90 native, sub.cpp converted) must print
! the identical output; on the current bug it prints FAIL + zeroed b/d/e.
program driver
  use pmod
  implicit none
  integer :: i, j, b(5), d(5), e(5)
  logical :: ok
  a = (/ (i, i = 1, 9) /)
  c = (/ (i, i = 0, 9) /)
  do j = 1, 9
    do i = 1, 9
      m(i, j) = i + 10 * j
    end do
  end do
  call sub_read(b, d, e)
  ok = .true.
  do i = 1, 5
    if (b(i) /= 11 - 2 * i) ok = .false.   ! b = 9 7 5 3 1
    if (d(i) /= 11 - 2 * i) ok = .false.   ! d = 9 7 5 3 1
    if (e(i) /= 41 - 2 * i) ok = .false.   ! e = 39 37 35 33 31
  end do
  if (ok) then
    print *, 'PASS: module array descending section read'
  else
    print *, 'FAIL: module array descending section read'
  end if
  print *, 'b =', b
  print *, 'd =', d
  print *, 'e =', e
end program driver
