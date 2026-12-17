! gap_assumed_size_char_array_intent_in.f90
! Source: benchmark/029-netcdf-fortran/netcdf-fortran/fortran/nf_varmio.F90
!   (Function nf_put_varm_text_a, lines 104-170; also nf_vario.F90,
!    nf_varaio.F90, nf_varsio.F90, nf_attio.F90)
! Root cause: Forwarding an INTENT(IN) assumed-size CHARACTER array dummy
!   (e.g. Character(LEN=1), Intent(IN) :: text(*)) to a Fortran or BIND(C)
!   callee triggers f2c::char_array_pack(text, {elem_extent_of(text, 0)}, ...)
!   in src/alforce/lowering/_call_slot.py because text is non-definable and
!   actual_is_char_array is true. Since an assumed-size fstrs_view carries
!   sentinel extent 1, char_array_pack truncates the array to 1 element and
!   elements 2..N read out-of-bounds memory.
! Fortran:   PASS (all 4 configs: gfortran/ifort x i4/i8)
! alforce:   FAIL (DIFF / wrong elements 2..N in C++ runtime)

subroutine callee_char1(n, op, matched)
  implicit none
  integer, intent(in) :: n
  character(len=1), intent(in) :: op(*)
  integer, intent(out) :: matched
  integer :: i
  matched = 0
  do i = 1, n
    if (op(i) == achar(64 + i)) matched = matched + 1
  end do
end subroutine callee_char1

subroutine wrapper_char1(n, text, matched)
  implicit none
  integer, intent(in) :: n
  character(len=1), intent(in) :: text(*)
  integer, intent(out) :: matched
  interface
    subroutine callee_char1(n, op, matched)
      integer, intent(in) :: n
      character(len=1), intent(in) :: op(*)
      integer, intent(out) :: matched
    end subroutine callee_char1
  end interface
  call callee_char1(n, text, matched)
end subroutine wrapper_char1

subroutine wrapper_bindc(text, nlen)
  use, intrinsic :: iso_c_binding, only: c_char, c_size_t
  implicit none
  character(kind=c_char), intent(in) :: text(*)
  integer, intent(out) :: nlen
  interface
    function c_strlen(s) result(res) bind(C, name="strlen")
      use, intrinsic :: iso_c_binding, only: c_char, c_size_t
      implicit none
      character(kind=c_char), intent(in) :: s(*)
      integer(c_size_t) :: res
    end function c_strlen
  end interface
  nlen = int(c_strlen(text))
end subroutine wrapper_bindc

subroutine callee_char3(n, op, matched)
  implicit none
  integer, intent(in) :: n
  character(len=3), intent(in) :: op(*)
  integer, intent(out) :: matched
  character(len=3) :: expected(4)
  integer :: i
  expected(1) = 'ABC'
  expected(2) = 'DEF'
  expected(3) = 'GHI'
  expected(4) = 'JKL'
  matched = 0
  do i = 1, n
    if (op(i) == expected(i)) matched = matched + 1
  end do
end subroutine callee_char3

subroutine wrapper_char3(n, text, matched)
  implicit none
  integer, intent(in) :: n
  character(len=3), intent(in) :: text(*)
  integer, intent(out) :: matched
  interface
    subroutine callee_char3(n, op, matched)
      integer, intent(in) :: n
      character(len=3), intent(in) :: op(*)
      integer, intent(out) :: matched
    end subroutine callee_char3
  end interface
  call callee_char3(n, text, matched)
end subroutine wrapper_char3

program gap_assumed_size_char_array_intent_in
  use, intrinsic :: iso_c_binding, only: c_char, c_null_char
  implicit none
  character(len=1) :: buf1(16)
  character(kind=c_char) :: cbuf(7)
  character(len=3) :: buf3(4)
  integer :: i, m1, m3, nlen
  logical :: ok1, ok2, ok3

  interface
    subroutine wrapper_char1(n, text, matched)
      integer, intent(in) :: n
      character(len=1), intent(in) :: text(*)
      integer, intent(out) :: matched
    end subroutine wrapper_char1

    subroutine wrapper_bindc(text, nlen)
      use, intrinsic :: iso_c_binding, only: c_char
      character(kind=c_char), intent(in) :: text(*)
      integer, intent(out) :: nlen
    end subroutine wrapper_bindc

    subroutine wrapper_char3(n, text, matched)
      integer, intent(in) :: n
      character(len=3), intent(in) :: text(*)
      integer, intent(out) :: matched
    end subroutine wrapper_char3
  end interface

  do i = 1, 16
    buf1(i) = achar(64 + i)
  end do
  cbuf = (/ 'N', 'E', 'T', 'C', 'D', 'F', c_null_char /)
  buf3(1) = 'ABC'
  buf3(2) = 'DEF'
  buf3(3) = 'GHI'
  buf3(4) = 'JKL'

  call wrapper_char1(16, buf1, m1)
  call wrapper_bindc(cbuf, nlen)
  call wrapper_char3(4, buf3, m3)

  ok1 = (m1 == 16)
  ok2 = (nlen == 6)
  ok3 = (m3 == 4)

  if (ok1) then
    print *, 'CASE1 PASS'
  else
    print *, 'CASE1 FAIL', m1
  end if

  if (ok2) then
    print *, 'CASE2 PASS'
  else
    print *, 'CASE2 FAIL', nlen
  end if

  if (ok3) then
    print *, 'CASE3 PASS'
  else
    print *, 'CASE3 FAIL', m3
  end if

  if (ok1 .and. ok2 .and. ok3) then
    print *, 'PASS'
  else
    print *, 'FAIL'
  end if
end program gap_assumed_size_char_array_intent_in
