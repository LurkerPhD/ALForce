! ------------------------------------------------------------------------
! An ac-value that is an ARRAY contributes ALL its elements, in array
! element order (F2018 7.4.4.2: the constructor's values are the ac-values
! concatenated) — never the array as a single value.
!
! ``(/ ((/ -i, -i, i*2 /), i = 1, n) /)`` is 3*n integers, and a scalar or a
! generator may be written beside it in any order.
! ------------------------------------------------------------------------

program ac_value_array
  implicit none
  integer :: i, n

  n = 3
  print *, (/ ((/ -i, -i, i*2 /), i = 1, n) /)
  print *, size((/ ((/ -i, -i, i*2 /), i = 1, n) /))
  print *, sum((/ ((/ -i, -i, i*2 /), i = 1, n) /))
  print *, (/ 7, 8, ((/ i, 10*i /), i = 1, 2) /)

  ! The same shape materialized into a variable.
  block
    integer :: v(9)
    v = (/ ((/ -i, -i, i*2 /), i = 1, n) /)
    print *, v
  end block
end program ac_value_array
