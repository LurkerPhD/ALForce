C Subscripted array member: B4(2) is aligned with K100, so the B4
C array view must start 4 bytes BEFORE K100 in the shared buffer.
      PROGRAM SUBEQ
      CHARACTER*100 K100
      CHARACTER*80 K80
      CHARACTER*8 K8
      INTEGER B4(2)
      EQUIVALENCE (K100,K80,K8,B4(2))
      K100 = 'HELLO WORLD'
      PRINT *, K80(1:5)
      PRINT *, K8
      B4(1) = 123456789
      PRINT *, K100(1:4)
      END
