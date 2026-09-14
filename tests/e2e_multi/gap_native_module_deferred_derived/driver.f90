! gap_native_module_deferred_derived — native Fortran entry point.
program driver
  use mod_b, only: arr
  implicit none
  integer :: n
  allocate(arr(3))
  call check(n)
  write(6, '(a,i0)') 'size(arr) = ', n
end program driver
