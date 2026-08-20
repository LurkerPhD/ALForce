C gap_local_char_len_from_dummy/shift_sub.f
C Source: benchmarks/MYSTRAN/Source/LK1/L1A/CSHIFT.f90 (faithful reduction).
C Stays native Fortran.  The dummy CARD_SHIFTED is declared with the length
C of another dummy, so under -fcheck=all gfortran verifies the actual string
C length at run time.
      SUBROUTINE SHIFT_SUB ( CARD, CARD_SHIFTED )
      CHARACTER(LEN=*), INTENT(IN) :: CARD
      CHARACTER(LEN=LEN(CARD)), INTENT(OUT) :: CARD_SHIFTED
      CARD_SHIFTED = CARD
      END
