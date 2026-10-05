C gap_data_save_logical_reset.f -- source: benchmarks/NASTRAN-95/source/mis/eandm.f
C EDD cycle: eandm (WIP, mis)  failure: DIFF T01-19-1A (COMBIN FATAL:
C   "HCFLDS AND REMFLS HAVE DIFFERENT NUMBERS OF COLUMNS")
C
C Root cause: DATA-initialized SAVE scalar (LOGICAL DONE) loses its
C cross-call state when the unit ALSO contains an array DATA statement
C with Hollerith/function-call values (here: DATA NAM / 4HEAND, 4HM /).
C alforce then emits the scalar DATA init as an entry-time assignment
C (`done = false;` at function entry) instead of hoisting it into a
C static file-scope initializer. Under -fno-automatic the Fortran
C variable is SAVE-like and retains the value set by `DONE = .TRUE.`
C (eandm.f label 280) across calls; the entry-time reset destroys that
C state, so KCOUNT is re-zeroed on every call and the HCFLDS/REMFLS
C data-block trailers (written by EANDM, validated by COMBIN) get wrong
C column counts.
C
C Fortran:   通过 (编译并运行，输出 KCOUNT= 6)
C alforce:   失败 (DIFF: 每次调用重置 DONE，输出 KCOUNT= 3 而非 6)
C NEEDS_FNO_AUTOMATIC
      PROGRAM GAP_DATA_SAVE_LOGICAL_RESET
      INTEGER KCOUNT
      CALL GAP_SUB (1, KCOUNT)
      CALL GAP_SUB (2, KCOUNT)
      PRINT *, 'KCOUNT=', KCOUNT
      END
      SUBROUTINE GAP_SUB (IDO, KCOUNT)
      INTEGER IDO, KCOUNT
      INTEGER NAM(2), MCB(7)
      LOGICAL DONE
      DATA NAM / 4HEAND, 4HM   /
      DATA MCB / 304, 0, 0, 2, 1, 0, 0 /
      DATA DONE / .FALSE. /
      IF (.NOT.DONE) KCOUNT = 0
      KCOUNT = KCOUNT + 3
      DONE = .TRUE.
      RETURN
      END
