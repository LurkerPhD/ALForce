      SUBROUTINE ADRPRT
      INTEGER  TSAVE(5)
      COMMON /OUTPUT/ HEAD(5)
      DO 5 I = 1,5
    5 TSAVE(I) = HEAD(I)
      END

      SUBROUTINE HEAD (DTYP,PLTP,MTYP,IDAT)
        print *, 'ERROR: HEAD subroutine shouldnt be called'
      end subroutine head

      program gap_wh_inptt2_2
      implicit none
      call adrprt
      print *, 'PASS: gap_wh_inptt2_2'
      end program gap_wh_inptt2_2