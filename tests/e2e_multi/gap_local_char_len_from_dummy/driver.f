C gap_local_char_len_from_dummy/driver.f
C Native Fortran driver (mirrors the MYSTRAN caller of CC_TITL).
      PROGRAM DRIVER
      CHARACTER*256 CARD
      CARD = 'TITLE = HELLO WORLD'
      CALL MAIN_SUB ( CARD )
      END
