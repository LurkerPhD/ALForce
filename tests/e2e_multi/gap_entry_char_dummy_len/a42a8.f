C gap_entry_char_dummy_len/a42a8.f
C Source: benchmarks/NASTRAN-95/source/mis/a42a8.f (faithful reduction)
C SUBROUTINE A42A8 with ENTRY A42K8 whose dummy KC is CHARACTER*8.
C The Fortran ABI passes a hidden string-length argument after every
C CHARACTER argument — the ENTRY signature must reserve the slot AND
C the call site must pass it.
      SUBROUTINE A42A8 (A,B,C)
      CHARACTER*8     KC
      REAL            A,     B
      REAL            C(2)
      ENTRY A42K8 (A,B,KC)
      KC = 'HELLO   '
      RETURN
      END
