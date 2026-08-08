C gap_equiv_scalar_array_overlay.f — Source: benchmarks/NASTRAN-95/source/mis/ffread.f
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
C The Fortran reference compiles with -finit-local-zero, so A(2)..A(94)
C are zero-initialized and the sum is 0 → PASS.  The generated C++ has
C only the 8-byte a1 slot; A(2)..A(10) read uninitialized stack bytes,
C so the sum is garbage → FAIL (DIFF).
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
