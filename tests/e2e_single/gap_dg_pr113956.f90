! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / pr113956.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: no matching function for call to
! ‘f2c::ptr_array<f2c::fstring_dyn>::bind_to(f2c::fstrs_view&)’
! ------------------------------------------------------------------------

! { dg-do run }
! Test the fix for PR113956
! Contributed by David Binderman  <dcb314@hotmail.com>
module m
contains
  subroutine test_array_char(p, x)
    character(*), target  :: x(:)
    character(:), pointer :: p(:)
    p => x                       ! ICE
  end subroutine
end module

  use m
  character(:), allocatable, target :: chr(:)
  character(:), pointer :: p(:)
  chr = ["ab","cd"]
  call test_array_char (p, chr)
  if (loc (chr) .ne. loc (p)) stop 1
  if (len (p) .ne. 2) stop 2
  if (any (p .ne. chr)) stop 3
end
