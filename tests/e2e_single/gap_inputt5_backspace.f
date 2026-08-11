C gap_inputt5_backspace.f — Source: benchmarks/NASTRAN-95/source/mis/inptt5.f
C EDD cycle: inptt4  Failure: DIFF (T01-23-1A — INPUTT5 cannot recover matrix
C            from formatted tape written by OUTPUT5; "LL,NC = 1 1 IMHERE = 700")
C
C INPTT5 (P4=1, formatted/BCD tape) reads an OUTPUT5-style tape:
C   record 1: TAPEID         (4A4,5I8)
C   record 2: "column 0"     (3I8)          NC=0, JB=1, JE=1
C   record 3: matrix header  (D26.17,6I8,2A4)
C   record 4: first column   (3I8)          NC=1, JB=1, JE=44
C   record 5+: column data   (10E13.6)
C
C INPTT5 statement 510 reads record 2 via FORMAT (3I8,/,(5D26.17)) (P41D
C initial state), the '/' consumes part of record 3; NC=0 -> statement 550
C does BACKSPACE / BACKSPACE and re-reads the header with
C (3I8,/,D26.17,6I8,2A4).  After the header, TYPE=1 sets P41S, and
C statement 510 reads the column data with (3I8,/,(10E13.6)).
C
C Failure mode in the NASTRAN run: the first column record read fails
C ("TAPE ERROR DURING READ/INPUTT5 ... LL,NC = 1 1 IMHERE = 700",
C IMHERE negated by the 770 handler).  This test reproduces the same
C read sequence: TAPEID read, 510 first read (P41D path), 550 header
C re-read after double BACKSPACE, then 510 second read of the column
C data (P41S path), checking NC/JB/JE and the recovered values.
C
C Fortran:  OK (compiles and runs; all reads succeed)
C deepf2c:  FAIL (DIFF — column data re-read after BACKSPACE misparses)
      PROGRAM GAP_INPTT5_BACKSPACE
      IMPLICIT INTEGER (A-Z)
      CHARACTER*8 TID1,TID2, MAC1,MAC2, FN1,FN2
      DOUBLE PRECISION DX, DZ(7)
      REAL RZ(50)
C     --- write the OUTPUT5-style formatted tape ---
      OPEN(16, FILE='tape.dat', STATUS='UNKNOWN')
      WRITE(16, '(4A4,5I8)') 'YOURFEET', 8,11,26,1028,1
      WRITE(16, '(3I8)') 0,1,1
      WRITE(16, '(D26.17,6I8,2A4)') 0.0D0, 1,48,2,1,14,2916,'MYFOOT'
      WRITE(16, '(3I8)') 1,1,44
      WRITE(16, '(10E13.6)') (0.1E0*J, J=1,44)
      CLOSE(16)
C     --- reopen and mimic INPTT5 processing ---
      OPEN(16, FILE='tape.dat', STATUS='OLD')
      REWIND 16
      READ(16, '(4A4,5I8)') TID1,TID2,MAC1,MAC2,DT1,DT2,DT3,IBUF,K
C     --- INPTT5 state after statements 205-217 (P4=1 => P41=.TRUE.) ---
      P40S = .FALSE.
      P41S = .FALSE.
      P40D = .FALSE.
      P41D = .TRUE.
      P41C = .FALSE.
C     --- stmt 510, first pass (P41D path): NC=0 -> header path ---
      NC=0
      READ(16, '(3I8,/,(5D26.17))') NC,JB,JE,(DZ(J),J=JB,JE)
      PRINT *, '510a: NC=',NC,' JB=',JB,' JE=',JE
C     --- stmt 550: double BACKSPACE, re-read matrix header ---
      BACKSPACE 16
      BACKSPACE 16
      K=-9
      READ(16, '(3I8,/,D26.17,6I8,2A4)') K,J,J,DX,COL,ROW,FORM,TYPE,
     1                                    MAX,DENS,FN1,FN2
      PRINT *, '550: K=',K,' COL=',COL,' ROW=',ROW,' FORM=',FORM,
     1         ' TYPE=',TYPE,' MAX=',MAX,' DENS=',DENS,' FN=',FN1,FN2
      IF (COL.NE.1 .OR. ROW.NE.48 .OR. FORM.NE.2 .OR. TYPE.NE.1) THEN
        PRINT *, 'GAP FAIL (header misread)'
        STOP
      END IF
C     --- header TYPE=1 => P41S path (stmt 600) ---
      P41S = .TRUE.
      P41D = .FALSE.
C     --- stmt 510, second pass (P41S path): read column 1 data ---
      NC=0
      READ(16, '(3I8,/,(10E13.6))') NC,JB,JE,(RZ(J),J=JB,JE)
      PRINT *, '510b: NC=',NC,' JB=',JB,' JE=',JE,' RZ(1)=',RZ(1),
     1         ' RZ(44)=',RZ(44)
      IF (NC.EQ.1 .AND. JB.EQ.1 .AND. JE.EQ.44
     1    .AND. ABS(RZ(1)-0.1).LT.1E-4 .AND. ABS(RZ(44)-4.4).LT.1E-4)
     2    THEN
        PRINT *, 'GAP PASS'
      ELSE
        PRINT *, 'GAP FAIL (column data misread)'
      END IF
      END
