      SUBROUTINE BUG
      CHARACTER*4     A(28)
      CHARACTER*8     B(14),    ERR
      EQUIVALENCE     (A(1),B(1))
      DATA       ERR      / '(ERR)'  /
      ENTRY BUG1
      L = 2
      B(L) = ERR
      print *, B(2)
      RETURN
      END

      program main
        call bug1
      end
