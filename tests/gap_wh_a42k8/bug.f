C gap_wh_a42k8/bug.f — Source: benchmarks/NASTRAN-95/source/mis/bug.f
C Calls A42K8 (a function ENTRY) as a subroutine: CALL A42K8(...)
C deepf2c generates inline "void a42k8_()" forward decl for the Call,
C but a42a8.h declares "f2c_integer a42k8_()" — conflicting decl error.
      SUBROUTINE BUG
      DIMENSION NAME(3), B(14)
      CALL A42K8 (NAME(1), NAME(2), B(1))
      PRINT *, 'PASS'
      RETURN
      END
