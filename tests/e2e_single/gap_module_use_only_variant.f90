! Discriminating variant for module_use_only: own-module PARAMETERs read by a
! CONTAINS child through host association, in EXPRESSION paths as well as the
! I/O list (the base failure only exercised the I/O list).  A proxy fix that
! special-cases only I/O lowering would still mangle the expression-path
! references (F2C_ABI_MODULE(mod, param) — no definition exists for a
! PARAMETER) and fail to compile; a scalar-only or integer-only proxy would
! fail on the real/array PARAMETERs.
module gap_lib
  implicit none
  integer, parameter :: k1 = 1, k2 = 2
  real, parameter :: factor = 2.5
  integer, parameter :: arr(3) = (/ 4, 5, 6 /)
  integer :: n1 = 10, n2 = 20
contains
  subroutine show_all()
    integer :: s
    s = k1 + k2
    write(6, '(2i3)') s, k1 * 10
    write(6, '(3i3)') arr
    write(6, '(f4.1)') factor * 2.0
    write(6, '(2i3)') n1, n2
  end subroutine show_all
end module gap_lib

program test_variant
  use gap_lib, only: k1, n1, show_all
  write(6, '(i3)') k1
  call show_all()
end program test_variant
