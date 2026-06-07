      subroutine sub(num)
      implicit none
      integer num
      write(6, '(i3)') num
      end

      program prog
      call sub(1)
      end
