      module m_char_concat_retbuf
      implicit none
      contains
      function to_copy(s) result(r)
      character(len=*), intent(in) :: s
      character(len=len(s)) :: r
      r = s
      end function to_copy

      function join_str(a, b) result(res)
      character(len=*), intent(in) :: a, b
      character(len=len(a)+len(b)) :: res
      res = a // to_copy(b)
      end function join_str
      end module m_char_concat_retbuf

      program perf_char_concat_retbuf
      use m_char_concat_retbuf
      implicit none
      character(len=:), allocatable :: s
      character(len=64) :: chunk
      integer :: i, rep, total

      chunk = '0123456789abcdefghijklmnopqrstuvwxyz' //
     &        'ABCDEFGHIJKLMNOPQRSTUVWXYZ-_'
      total = 0
      do rep = 1, 8
        s = ''
        do i = 1, 1200
          s = join_str(s, chunk)
        end do
        total = total + len(s) + iachar(s(len(s):len(s)))
      end do
      print '(I12)', total
      end program perf_char_concat_retbuf
