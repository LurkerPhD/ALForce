      SUBROUTINE ALG11
      dimension IDATA(6), RDATA(6), NAME1(2), NAME2(2)
      EQUIVALENCE    (IDATA(1),RDATA(1))
      DATA    NAME1, NAME2 /4HPLOA,4HD2  ,4HTEMP,4H    /
      IDATA(1) = NAME1(1)
      IDATA(2) = NAME1(2)
      IDATA(3) = NAME2(1)
      IDATA(4) = NAME2(2)

      print *, 'IDATA(1)=', IDATA(1), 'IDATA(2)=', IDATA(2)
      print *, 'IDATA(3)=', IDATA(3), 'IDATA(4)=', IDATA(4)

      end

      program main
        call alg11
        end program main