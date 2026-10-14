! gap_char_literal_literal_concat — native Fortran entry point (mirrors the
! production mixed build, where the driver stays native Fortran and only the
! consumer is converted).  Calls the converted GAP_SUB; the self-check lives
! in sub.f90 so it runs on both sides of the diff.
      PROGRAM GAP_DRIVER
      CALL GAP_SUB
      END PROGRAM GAP_DRIVER
