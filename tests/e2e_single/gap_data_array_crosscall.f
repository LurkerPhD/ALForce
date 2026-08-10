C gap_data_array_crosscall.f -- source: benchmarks/NASTRAN-95/source/mis/eandm.f
C EDD cycle: eadd (mis)  failure: DIFF T01-19-1A (COMBIN FATAL:
C   "HCFLDS AND REMFLS HAVE DIFFERENT NUMBERS OF COLUMNS")
C
C Root cause: a DATA-initialized INTEGER ARRAY (here MCB, DATA MCB
C /304,0,0,2,1,0,0/) must keep its SAVE state across calls -- under
C -fno-automatic (and by default in gfortran) DATA variables are
C SAVE-like, so a counter element (MCB(2)) accumulates across calls.
C deepf2c hoists SCALAR DATA inits to file-scope static initializers
C (see fix 82349e4f for LOGICAL DONE in eandm.f) but still emits ARRAY
C DATA inits as function-entry assignments (`mcb(1)=304; mcb(2)=0; ...`
C at the top of the translated body), which reset the array on EVERY
C call. In eandm.f the MCB trailer column counter must accumulate
C (HCFLDS column count grows 1..6 across the six EANDM invocations of
C the T01-19-1A run; validated later by COMBIN). With the array reset
C each call, HCFLDS keeps column count 1 and COMBIN aborts with the
C "SCRATCH DATA BLOCKS HCFLDS AND REMFLS HAVE DIFFERENT NUMBERS OF
C COLUMNS" fatal message, so the benchmark output is truncated (DIFF).
C
C Minimal repro: DATA-initialized integer array with a counter element
C incremented on each call. Fortran (-fno-automatic) prints 1,2,3
C (accumulated: MCB(2)=0 initially, +1 on each call); deepf2c prints
C 1,1,1 (reset to 0 at entry, then +1).
C
C Fortran:   通过 (编译并运行，输出 1,2,3)
C deepf2c:   失败 (DIFF: 每次调用重置 MCB(2)，输出 1,1,1)
C NEEDS_FNO_AUTOMATIC
      SUBROUTINE TALLY
      INTEGER MCB(7)
      DATA MCB / 304, 0, 0, 2, 1, 0, 0 /
      MCB(2) = MCB(2) + 1
      PRINT *, MCB(2)
      END
      PROGRAM GAP_DATA_ARRAY_CROSSCALL
      INTEGER I
      DO 10 I = 1, 3
      CALL TALLY
   10 CONTINUE
      END
