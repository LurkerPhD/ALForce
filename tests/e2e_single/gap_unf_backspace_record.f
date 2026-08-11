C gap_unf_backspace_record.f — Source: benchmarks/NASTRAN-95/source/mis/inptt5.f
C EDD cycle: inptt4  Failure: DIFF (T01-23-1A — INPUTT5 recovering binary
C            tape written by DUMMOD5: recovered file names print as binary
C            garbage (^@^@^@^@^A^@^@^@) instead of 'OQG1')
C
C Root cause (confirmed by attribution):
C   inptt5.f P40 (unformatted) path reads DUMMOD5's binary tape:
C     - stmt 500: READ (INPUT) TAPEID        → consumes 8 B of the
C       matrix-header record (2 INTEGERs)
C     - stmt 550: BACKSPACE INPUT            → must rewind to the START
C       of that record
C     - stmt 550: READ (INPUT) K,J,J,DX,...,FN(1,LL),FN(2,LL)
C       → re-reads the full record so FN = matrix name ('OQG1')
C   src/runtime/unit_manager.h backspace_unit() is implemented for
C   FORMATTED files only: it scans backwards for '\n' bytes to find
C   record boundaries.  On an UNFORMATTED (binary) file there are no
C   newlines — the scan finds none and repositions to BOF (or a random
C   offset where a 0x0A byte happens to appear), so the re-read lands
C   at the wrong record and FN comes out as raw binary garbage.
C
C This test reproduces the exact semantic chain: read part of an
C unformatted record, BACKSPACE, re-read the whole record, then read
C the next record.  Values 101..104 / 201..204 contain no 0x0A bytes
C in any -i4/-i8 layout so the failure is deterministic.
C
C Variables (not literals) are used on the write side so the record
C layout matches the compiler's INTEGER width in every -i4/-i8 config.
C
C Fortran:  OK (compiles and runs; BACKSPACE returns to record start)
C deepf2c:  FAIL (DIFF — binary BACKSPACE scans for '\n' and lands at
C            the wrong offset)
      PROGRAM GAP_UNF_BACKSPACE
      IMPLICIT INTEGER (A-Z)
      INTEGER A(9),B(2),C(4),D(4),I
C     --- write a 3-record unformatted tape (DUMMOD5-like) ---
      OPEN(15, FILE='gap_unf.dat', FORM='UNFORMATTED', STATUS='UNKNOWN')
      WRITE(15) 11,22,33,44,55,66,77,88,99
      WRITE(15) 101,102,103,104
      WRITE(15) 201,202,203,204
      CLOSE(15)
C     --- reopen; read record 1 fully, then PART of record 2 ---
      OPEN(15, FILE='gap_unf.dat', FORM='UNFORMATTED', STATUS='OLD')
      READ(15) (A(I),I=1,9)
      READ(15) B(1),B(2)
C     --- BACKSPACE: must rewind to the START of record 2 ---
      BACKSPACE 15
C     --- re-read record 2 fully, then record 3 ---
      READ(15) (C(I),I=1,4)
      READ(15) (D(I),I=1,4)
      CLOSE(15)
      PRINT *, 'REC1:', (A(I),I=1,9)
      PRINT *, 'PART:', B(1),B(2)
      PRINT *, 'REC2:', (C(I),I=1,4)
      PRINT *, 'REC3:', (D(I),I=1,4)
      IF (A(1).EQ.11 .AND. A(9).EQ.99 .AND. B(1).EQ.101 .AND.
     1    B(2).EQ.102 .AND. C(1).EQ.101 .AND. C(4).EQ.104 .AND.
     2    D(1).EQ.201 .AND. D(4).EQ.204) THEN
        PRINT *, 'GAP PASS'
      ELSE
        PRINT *, 'GAP FAIL (BACKSPACE on unformatted file mispositions)'
      END IF
      END
