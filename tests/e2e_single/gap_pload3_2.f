C gap_pload3_2 — EQUIVALENCE overflow: bgpd(4)/dshp(3,32) size mismatch
C Source: benchmarks/NASTRAN-95/source/mis/pload3.f
C   EQUIVALENCE (BGPD(1),IBGPD(1),DSHP(1,1))
C   BGPD(4) = 4 REALs (16 bytes)
C   DSHP(3,32) = 96 DOUBLE PRECISIONs (768 bytes)
C deepf2c: bgpd(96) REALs = 384 bytes, dshp ptr = bgpd.data (same 384 bytes)
C   dshp[95] at offset 760 overflows by 376 bytes → heap corruption
C Subsequent large heap allocation (like ihex's cn(3,32)=96 doubles)
C   encounters corrupted heap metadata → malloc(): invalid size
C
C Fortran: OK (allocates max of equivalenced arrays = 768 bytes)
C deepf2c: FAIL (heap corruption → crash on subsequent allocation)
      SUBROUTINE EQUIV_OVERFLOW
      REAL BGPD(4)
      DOUBLE PRECISION DSHP(3,32)
      EQUIVALENCE (BGPD(1), DSHP(1,1))
      INTEGER II, JJ

C     Write to all DSHP elements — overflows bgpd's allocation in C++
      DO 150 II = 1, 3
      DO 150 JJ = 1, 32
      DSHP(II, JJ) = DBLE(II * JJ) * 0.01D0
  150 CONTINUE
      PRINT *, 'EQUIV_OVERFLOW done, DSHP(3,32)=', DSHP(3,32)
      RETURN
      END

C     Subroutine that allocates large 2D array (like ihex's cn(3,32))
C     This hits corrupted heap metadata if called after EQUIV_OVERFLOW
      SUBROUTINE LARGE_ALLOC
      DOUBLE PRECISION CN(3,32)
      INTEGER II, JJ
      DO 150 II = 1, 3
      DO 150 JJ = 1, 32
      CN(II, JJ) = DBLE(II * JJ) * 0.01D0
  150 CONTINUE
      PRINT *, 'LARGE_ALLOC done, CN(3,32)=', CN(3,32)
      RETURN
      END

      PROGRAM GAP_EQUIV_OVERFLOW
      CALL EQUIV_OVERFLOW
C     This allocation crashes if previous overflow corrupted heap
      CALL LARGE_ALLOC
      PRINT *, 'PASS: gap_pload3_2'
      END
