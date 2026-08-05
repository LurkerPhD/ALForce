C Bridge group: K80 is a member of group 1 and the primary of group 2.
C B4(1) must bind into the SAME shared buffer as group 1 (no duplicate
C re-declaration of K80, single storage extent).
      PROGRAM BRIDGEEQ
      CHARACTER*100 K100
      CHARACTER*80 K80
      INTEGER B4(2)
      EQUIVALENCE (K100,K80)
      EQUIVALENCE (K80,B4(1))
      K100 = 'HELLO WORLD'
      PRINT *, K80(1:5)
      B4(2) = 123456789
      PRINT *, K100(5:8)
      END
