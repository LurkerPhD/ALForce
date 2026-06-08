      PROGRAM CABS_example
        integer pos(2)
        character*256 string
        pos(1) = 0
        pos(2) = 1
        string = "aafdsdfaf"
        string(pos(1):pos(2)) = adjustr( string(pos(1):pos(2)) )

        print *,string
      END
