! ------------------------------------------------------------------------
! Discriminating variant for gap_dg_array_constructor_37:
! Tests length-bounded scalar CHARACTER format operands across all shapes
! (fstring<N>, fstring_view, substr_proxy, fortran_char, common_ref)
! and F2018 13.2.2 para 2 (trailing '$' after closing ')' is ignored).
! ------------------------------------------------------------------------
program gap_dg_array_constructor_37_variant
   implicit none
   character(6) :: arr(2)
   character(10) :: f_after, f_in, s, s2
   character(20) :: buf
   character(:), allocatable :: afmt, afmt2
   character(6) :: cfmt, ctail
   common /fmtblk/ cfmt, ctail
   integer :: u

   arr(1) = '(a,i3)'
   arr(2) = '$     '
   write(*, arr(1)) 'A=', 7

   f_after = '(a,i3)$   '
   write(*, f_after) 'B=', 8

   f_in = '(a,i3,$)  '
   write(*, f_in) 'I=', 1
   write(*, '(a)') '!'

   s = '(a,i3)$   '
   s2 = '(a2,i3)$  '
   call test_assumed(s(1:6), s2(1:7))

   write(*, s(1:6)) 'E=', 11
   buf = ' '
   write(buf, s(1:6)) 'F=', 12
   write(*, '(a)') trim(buf)

   afmt = '(a,i3)'
   afmt2 = '(a2,i3)'
   write(*, afmt) 'J=', 16
   buf = ' '
   write(buf, afmt) 'K=', 17
   call check_read(buf, afmt2)

   cfmt = '(a,i3)'
   ctail = '$     '
   write(*, cfmt) 'G=', 13

   write(*, arr(1)) trim(make_label(14)), 14

   u = 6
   write(u, arr(1)) 'H=', 15
contains
   subroutine test_assumed(fmt, fmt2)
      character(len=*), intent(in) :: fmt, fmt2
      character(20) :: ibuf
      character(2) :: tag
      integer :: val
      write(*, fmt) 'C=', 9
      ibuf = ' '
      write(ibuf, fmt) 'D=', 10
      write(*, '(a)') trim(ibuf)
      read(ibuf, fmt2) tag, val
      write(*, '(a,a,i3)') 'R=', tag, val
   end subroutine test_assumed

   subroutine check_read(ibuf, fmt2)
      character(len=*), intent(in) :: ibuf, fmt2
      character(2) :: tag
      integer :: val
      read(ibuf, fmt2) tag, val
      write(*, '(a,a,i3)') 'Q=', tag, val
   end subroutine check_read

   function make_label(n) result(res)
      integer, intent(in) :: n
      character(10) :: res
      character(10) :: lf
      lf = '(a,i0)    '
      res = ' '
      write(res, lf) 'N', n
   end function make_label
end program gap_dg_array_constructor_37_variant
