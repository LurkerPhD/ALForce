      program main
        INTEGER    A77777, A67777
C
      PARAMETER (A77777 = NOT(0))
      ! A77777 = NOT(0)
      PARAMETER (A67777 = ISHFT( ISHFT(A77777,1) , -1))  ! 2147483647

      print*, A77777
      print*, A67777
      end