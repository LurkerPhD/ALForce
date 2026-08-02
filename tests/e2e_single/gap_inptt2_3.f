      SUBROUTINE ALGPO
      INTEGER         TWO(32)
      COMMON /TWO   / TWO
      
      PRINT *, TWO(1), TWO(2), TWO(3), TWO(4), TWO(5), TWO(6)
      END


      program gap_wh_inptt2_3
      implicit none
      call ALGPO
      print *, 'PASS: gap_wh_inptt2_3'
      end program gap_wh_inptt2_3