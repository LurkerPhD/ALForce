      SUBROUTINE FRRD1D
C NEEDS_FNO_AUTOMATIC
      COMMON /SYSTEM/ KSYSTM(65), IFX
      EQUIVALENCE     (KSYSTM(55),IPREC)
      IPREC = 123
      IFX = IPREC
      print *, 'IFX = ', IFX

      ENTRY FRRD1E
      END

      program tests
      print *, 'Running FRRD1D test...'
      call frrd1d
      print *, 'Test completed.'
      end program tests