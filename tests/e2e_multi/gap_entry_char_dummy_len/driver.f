C gap_entry_char_dummy_len/driver.f — test driver (Fortran only)
      PROGRAM MAIN
      REAL NAME(3)
      NAME(1) = 1.0
      NAME(2) = 2.0
      CALL BUG(NAME)
      END
