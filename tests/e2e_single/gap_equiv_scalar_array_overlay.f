C gap_equiv_scalar_array_overlay.f — Source: benchmarks/NASTRAN-95/source/mis/ffread.f
C NEEDS_FNO_AUTOMATIC
C Siege cycle: baseline mixed build (all stems C++)  Failure: CRASHED
C (D01-00-0A: SIGSEGV in ffread_ at ffread.cpp:309, before any banner)
C Fortran:   OK (gfortran compiles & runs, exit 0, prints PASS)
C deepf2c:   FAIL (generated C++ prints garbage for A(2) / DIFF)
C
C Root cause: EQUIVALENCE (A1, A(1)) overlays scalar INTEGER A1 with
C INTEGER array A(94).  The equivalence group needs max(8, 94*8)=752
C bytes of storage, but deepf2c emits only `f2c_integer a1 = {0};`
C (8 bytes) on the stack and points a 94-element arr view at &a1.
C A(2)..A(94) then alias unrelated stack memory instead of the
C equivalence group's own storage.
C
C NEEDS_FNO_AUTOMATIC: gfortran's -finit-local-zero does NOT initialize
C EQUIVALENCE group storage (only automatic variables), so the reference
C would read uninitialized memory (UB, output varies run to run).
C -fno-automatic makes the group static storage (zero-initialized), so
C A(2)..A(10) are deterministically 0 → SUM=0 PASS.  deepf2c matches
C with --fno-automatic (its generated C++ binds the group to a shared
C zero-initialized buffer; before the fix the 94-element view pointed at
C the 8-byte scalar slot and read garbage → DIFF).
      PROGRAM GAP_EQUIV_SCALAR_ARRAY_OVERLAY
      INTEGER A1, A(94)
      INTEGER I, SUM
      EQUIVALENCE (A1, A(1))
      SUM = 0
      DO 10 I = 2, 10
         SUM = SUM + A(I)
   10 CONTINUE
      PRINT *, 'SUM=', SUM
      IF (SUM .EQ. 0) THEN
         PRINT *, 'PASS'
      ELSE
         PRINT *, 'FAIL: SUM =', SUM
      END IF
      END
