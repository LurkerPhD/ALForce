      subroutine unit_a
      integer j, m
      common /y/ j /w/ m
      j = 5
      m = 99
      end
      subroutine unit_b
      integer m
      print *, m
      end
      program main
      call unit_a()
      call unit_b()
      end
