C gap_do_var_as_assign.f — Source: benchmarks/NASTRAN-95/source/mis/alg01.f
C ifort:     OK (compile & run)
C alforce:   FAIL (build: variable used as both DO loop index AND
C                    regular assignment target is emitted as for-loop
C                    init, not as a local variable)
C
C Issue: When I is a DO loop index (DO 200 I=...) but also used as a
C        regular variable elsewhere (I=NDATA+1-II inside DO 120), the
C        generator emits "for (f2c_integer i = ...)" which scopes I
C        to the for-loop.  Later non-loop references to I find no
C        declaration.
      PROGRAM GAP_DO_VAR_AS_ASSIGN
      DIMENSION A(10)
      DO 110 I = 1, 5
      A(I) = I * 2
  110 CONTINUE
      DO 120 II = 1, 5
      I = 6 - II
      A(I) = I
  120 CONTINUE
      DO 200 I = 1, 5
      PRINT *, A(I)
  200 CONTINUE
      END
