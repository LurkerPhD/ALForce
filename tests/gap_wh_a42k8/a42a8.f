C gap_wh_a42k8/a42a8.f — Source: benchmarks/NASTRAN-95/source/mis/a42a8.f
C SUBROUTINE with function-style ENTRY (returns INTEGER).
C The ENTRY A42K8 is called as a subroutine from bug.f.
      SUBROUTINE A42A8 (A,B,C)
      DIMENSION A(1), B(1), C(1)
      RETURN
      ENTRY A42K8 (A,B,KC)
      KC = A(1) + B(1)
      RETURN
      END
