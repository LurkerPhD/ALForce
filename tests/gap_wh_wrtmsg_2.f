C gap_wh_wrtmsg_2.f — Source: benchmarks/NASTRAN-95/source/mis/wrtmsg.f
C Prod cycle: wrtmsg  Failure: BUILD_FAIL
C Fortran:   OK (compile & run)
C deepf2c:   FAIL (BUILD_FAIL)
C
C Root cause: EQUIVALENCE between implicitly-typed scalar base (XLST)
C and explicitly-declared array alias (LST(10)). The codegen emits the
C alias as a scalar reference (f2c_integer& lst = *reinterpret_cast<...>(&xlst))
C because the base has no explicit type declaration and is emitted as
C a scalar. But the alias is an array — subsequent lst[(j-1)] subscript
C on a scalar reference fails at compile time ("invalid types for array
C subscript").
C
C Fix: in _emit_equivalence_refs, when alias_dims is non-empty but the
C base is a scalar (implicitly typed or not dimensioned), emit the alias
C as a pointer (f2c_integer* lst = reinterpret_cast<...>(&xlst)) instead
C of a scalar reference, so array-style subscripting works.
      PROGRAM GAP_WH_WRTMSG_2
      INTEGER LST(10)
C XLST is NOT explicitly declared — implicitly REAL by naming convention
      EQUIVALENCE (XLST, LST)
      LST(1) = 42
      LST(2) = 99
C     implied-DO list uses array subscript on LST
      WRITE (*, '(2I4)') (LST(J), J=1, 2)
C     Expected:  42  99
      END
