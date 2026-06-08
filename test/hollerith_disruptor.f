      subroutine foo
      dimension MA1H(2), MCB(7)
      DATA   MCB/ 7*0 /, MA1H/ 4HEMA ,2H   /
      print*, MA1H
      end

      program blabla
      call foo
      end