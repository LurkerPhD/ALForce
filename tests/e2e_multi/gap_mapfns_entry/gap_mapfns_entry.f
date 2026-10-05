      PROGRAM GAP_MAPFNS_ENTRY
C     Test: FUNCTION with ENTRY points (bit operations)
C     Extracted from: benchmarks/NASTRAN-95/source/mis/mapfns.f
C
C     alforce generates the main FUNCTION body but loses all ENTRY
C     implementations — they are not converted to standalone C++
C     functions, making them unreachable from external callers.
C
      EXTERNAL ANDF
      INTEGER ANDF
      INTEGER I, J, K
      I = 12
      J = 10
      K = ANDF(I, J)
      PRINT *, 'ANDF(', I, ',', J, ') = ', K
      END
