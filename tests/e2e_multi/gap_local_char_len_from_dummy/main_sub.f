C gap_local_char_len_from_dummy/main_sub.f
C Source: benchmarks/MYSTRAN/Source/LK1/L1A-CC/CC_TITL.f90 (faithful reduction).
C A local CHARACTER variable whose length is the LEN(*) dummy's length is
C converted to fstring<1> by deepf2c; the hidden length passed on to the
C native-Fortran callee is then 1 instead of LEN(CARD), tripping gfortran's
C -fcheck=all string-length check ("Actual string length is shorter than
C the declared one for dummy argument 'card_shifted' (1/256)").
      SUBROUTINE MAIN_SUB ( CARD )
      CHARACTER(LEN=*), INTENT(IN) :: CARD
      CHARACTER(LEN=LEN(CARD))     :: C1
      INTERFACE
        SUBROUTINE SHIFT_SUB ( CARD, CARD_SHIFTED )
          CHARACTER(LEN=*), INTENT(IN) :: CARD
          CHARACTER(LEN=LEN(CARD)), INTENT(OUT) :: CARD_SHIFTED
        END SUBROUTINE SHIFT_SUB
      END INTERFACE
      CALL SHIFT_SUB ( CARD, C1 )
      WRITE(6,'(A)') TRIM(C1)
      END
