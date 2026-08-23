C gap_unf_empty_read_skip.f — Source: benchmarks/MYSTRAN/Source/UTIL/READ_L5A_UG_FOR_SUBCASE.f90
C EDD cycle: READ_L5A_UG_FOR_SUBCASE  Failure: DIFF (105_two_statsubs.bdf —
C            buckling eigenvalues wrong for STATSUB subcases; e.g.
C            4.971923E+02 vs 1.491577E+03, ratio 3.0)
C
C Root cause (confirmed by experiment):
C   READ_L5A_UG_FOR_SUBCASE positions at subcase ISUB's UG vector with
C       SKIP = (ISUB-1)*NDOFG
C       DO I = 1, SKIP
C          READ(L5A,IOSTAT=IOCHK)      ! empty READ — skip one unformatted record
C       ENDDO
C   An empty unformatted READ must skip the ENTIRE next record (header
C   marker + data + trailer marker).  deepf2c emits it as
C       f2c::read(unit).unformatted();
C   whose read_builder never calls _unformatted_read_marker() (that only
C   happens from the operator, overloads), so the destructor's
C   record-boundary fixup is skipped and the empty READ is a no-op.
C   Every SKIP iteration leaves the file position at the record start,
C   so the following READ(L5A) UG_COL(I) loop reads subcase 1's values
C   instead of subcase ISUB's → buckling eigenvalues for STATSUB>1
C   change (ratio 3.0 in 105_two_statsubs.bdf).
C
C This test reproduces the exact semantic chain: write 3 unformatted
C records (1.0, 2.0, 3.0), skip record 1 with an empty READ, then read
C the next record.  Fortran yields 2.0; the generated C++ yields 1.0.
C
C Fortran:  OK (compiles and runs; empty READ skips a record)
C deepf2c:  FAIL (DIFF — empty unformatted READ is a no-op)
      PROGRAM GAP_UNF_EMPTY_READ_SKIP
      INTEGER I, SKIP
      DOUBLE PRECISION VAL
      DOUBLE PRECISION BUF(3)
      OPEN(15, FILE='gap_unf_empty_read_skip.dat', FORM='UNFORMATTED',
     1     STATUS='UNKNOWN')
      DO I = 1, 3
         BUF(I) = DBLE(I)
         WRITE(15) BUF(I)
      ENDDO
      CLOSE(15)
      OPEN(15, FILE='gap_unf_empty_read_skip.dat', FORM='UNFORMATTED',
     1     STATUS='OLD')
      SKIP = 1
      DO I = 1, SKIP
         READ(15)
      ENDDO
      READ(15) VAL
      CLOSE(15, STATUS='DELETE')
      PRINT *, 'VAL =', VAL
      IF (VAL .EQ. 2.0D0) THEN
         PRINT *, 'GAP PASS'
      ELSE
         PRINT *, 'GAP FAIL (empty unformatted READ did not skip)'
      ENDIF
      END
