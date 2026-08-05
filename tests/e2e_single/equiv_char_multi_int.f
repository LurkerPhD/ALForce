C Mixed EQUIVALENCE group: different-length CHARACTER vars sharing
C storage with an INTEGER array member, mirroring NASTRAN khrbcd.f:
C   EQUIVALENCE (K100,K80,K8,B4(1))
C All members must bind into ONE shared buffer (group semantics), the
C CHARACTER members keep their own lengths, and the array view points
C into the same storage.
      PROGRAM MIXEQ
      CHARACTER*100 K100
      CHARACTER*80 K80
      CHARACTER*8 K8
      INTEGER B4(2)
      EQUIVALENCE (K100,K80,K8,B4(1))
      K100 = 'HELLO WORLD'
      PRINT *, K80(1:5)
      PRINT *, K8
      B4(2) = 123456789
      PRINT *, K100(9:12)
      K80 = 'ABCDEFGH'
      PRINT *, K100(1:8)
      END
