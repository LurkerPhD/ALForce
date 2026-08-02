      PROGRAM GAP_DTSHLD
C Source: benchmarks/NASTRAN-95/source/mis/dtshld.f
C Prod cycle: dtshld  Failure: CRASHED D05-02-1A (0.9s)
C
C Root cause: EQUIVALENCE chain through 2D arrays extends past the
C base array's allocation.  CTM(36,36)=1296 elements.  EQUIVALENCE
C (CMT(1025), QQQINV(1)) needs 360 elements starting at offset 1024,
C so max needed = 1024+360 = 1384 > 1296.
      DOUBLE PRECISION CTM(36,36), CMT(1296), QQQ(20,20)
      DOUBLE PRECISION QQQINV(360)
      EQUIVALENCE (CTM(1,1), CMT(1), QQQ(1,1))
      EQUIVALENCE (CMT(1025), QQQINV(1))
C     Write to QQQINV(360) = CMT(1024+359) = CMT(1383)
C     CMT only has 1296 elements.  Fortran EQUIVALENCE extends
C     the allocation to cover the max needed (1384), but direct
C     access through CMT(1383) is still out of bounds.
C     Access through QQQINV(360) works.
      QQQINV(360) = 42.0
      IF (QQQINV(360) .EQ. 42.0) PRINT *, 'PASS'
      IF (QQQINV(360) .NE. 42.0) PRINT *, 'FAIL'
      END
