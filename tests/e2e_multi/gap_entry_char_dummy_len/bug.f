C gap_entry_char_dummy_len/bug.f
C Source: benchmarks/NASTRAN-95/source/mis/bug.f (faithful reduction)
C CALL A42K8(NAME(1),NAME(2),B(1)) — the ENTRY's third dummy KC is
C CHARACTER*8, so the call must pass the hidden length argument.
      SUBROUTINE BUG (NAME)
      CHARACTER*8     B(14)
      REAL            NAME(3)
      CALL A42K8 (NAME(1),NAME(2),B(1))
      PRINT *, B(1)
      END
