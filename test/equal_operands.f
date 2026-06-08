        SUBROUTINE SB66CS (A)
            IMPLICIT  COMPLEX (A-H,O-Z)
            DIMENSION A(*)
            IF(A(1).EQ.(0.0,0.0)) then
              print *, 111
            else
              print *, 222
            endif
            print *, A(1)
        END

      PROGRAM main
        COMPLEX A, B, C
        A = (0,1)
        B = (1,0)
        C = (0,0)
        call SB66CS(A)
        call SB66CS(B)
        call SB66CS(C)
      END
