! A top-level BIND(C) procedure DEFINITION whose parameters must be emitted
! with the C ABI shape the C declaration (and the standard's interop mapping)
! gives them — not the Fortran view types the body uses internally.
!
!   character(kind=c_char)                -> char*   (no hidden length)
!   character(kind=c_char), dimension(2)  -> char*   (the ELEMENT, no length)
!   real(c_double), dimension(n)          -> f2c_r8* (the ELEMENT, not f2c::array)
!   integer(c_int), value                 -> f2c_i4  (by value, unchanged)
!
! Shape of arpack-ng SRC/icbadn.F90: an ISO_C_BINDING thunk called only from C.
subroutine c_probe(bmat, which, x, n) bind(c, name="c_probe")
  use :: iso_c_binding
  implicit none
  character(kind=c_char),                intent(in)    :: bmat
  character(kind=c_char), dimension(2),  intent(in)    :: which
  real(c_double),         dimension(n),  intent(inout) :: x
  integer(c_int),         value,         intent(in)    :: n

  character(len=2) :: w
  integer :: i

  do i = 1, 2
     w(i:i) = which(i)
  end do

  ! Result is observable through the C-visible output array, so the C caller
  ! in main.c can print it and the two builds can be compared.
  x(1) = real(iachar(bmat) + iachar(w(1:1)) + iachar(w(2:2)) + n, c_double)
  if (n >= 2) x(2) = x(2) + 2.0d0
end subroutine c_probe
