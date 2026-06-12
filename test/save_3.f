      subroutine sub
      common /com/ num
      save /com/
      num = num + 2
      end
      program main
      common /com/ num
      save /com/
      num = 3
      print*, num
      call sub
      print*, num
      call sub
      print*, num
      call sub
      print*, num
      end
