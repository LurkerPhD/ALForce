C Bridge with a longer member: M200 (200 chars) binds into group 1's
C shared buffer via K80 — the buffer must GROW to cover M200 while
C K100/K80 stay bound at offset 0 (single storage extent).
      PROGRAM BRIDGEGROW
      CHARACTER*100 K100
      CHARACTER*80 K80
      CHARACTER*200 M200
      EQUIVALENCE (K100,K80)
      EQUIVALENCE (K80,M200)
      M200 = 'HELLO WORLD'
      PRINT *, K100(1:5)
      PRINT *, K80(1:5)
      K100 = 'ABCDEFGH'
      PRINT *, M200(1:8)
      END
