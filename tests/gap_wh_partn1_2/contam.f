C gap_wh_partn1_2/contam.f — Source: benchmarks/NASTRAN-95/source/mis/mpyl.f
C Bug trigger: subroutine with A as 2D dummy array + ENTRY with different first arg
C This file, when converted alongside target.f, contaminates the type resolver
C causing 'a' to be treated as array type in target subroutines.
      SUBROUTINE MS(A,N,M)
      DIMENSION A(N,M)
      A(1,1) = 0.0
      RETURN
      ENTRY EN(X,N,M)
      X = 0.0
      RETURN
      END
