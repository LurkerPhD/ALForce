C gap_wh_dumod5_tape.f — Source: benchmarks/NASTRAN-95/source/mis/dumod5.f
C Siege cycle: dumod5  Failure: DIFF (T01-23-1A — binary tape corrupted)
C Fortran:   OK (compile & run)
C alforce:   FAIL (DIFF)
C
C Feature: WRITE unformatted with COMMON variables — common_ref<T> is
C a struct containing a pointer (8 bytes), but Fortran writes the
C underlying INTEGER value (4 bytes). When WRITE(TAPE) IBUF is
C translated, common_ref<f2c_integer> writes sizeof(ptr)=8 bytes
C instead of sizeof(int)=4 bytes, corrupting binary record format.
      PROGRAM GAP_WH_DUMOD5_TAPE
      COMMON /BLK/ I, J, K
      INTEGER I, J, K
      CHARACTER*4 C
      I = 12345
      J = 67890
      K = 11111
      OPEN(UNIT=10, FILE='/tmp/gap_tape_test.dat',
     1     FORM='UNFORMATTED', STATUS='UNKNOWN')
      WRITE(10) I, J, K
      CLOSE(10)
      OPEN(UNIT=11, FILE='/tmp/gap_tape_test.dat',
     1     FORM='UNFORMATTED', STATUS='OLD')
      READ(11) I, J, K
      CLOSE(11)
      C = 'OK'
      IF (I .NE. 12345) C = 'FAIL'
      IF (J .NE. 67890) C = 'FAIL'
      IF (K .NE. 11111) C = 'FAIL'
      PRINT *, C
      END
