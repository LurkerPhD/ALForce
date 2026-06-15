c     Subroutine with alternate return — tests positive/negative/zero
      subroutine check_val(x, *, *)
      implicit none
      integer x
      if (x .gt. 0) return 1
      if (x .lt. 0) return 2
      write(6, '(a)') 'sub: x is zero'
      return
      end
