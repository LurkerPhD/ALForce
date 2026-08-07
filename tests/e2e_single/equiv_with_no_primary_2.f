      PROGRAM T
      INTEGER A(15), B(10), C(10)
      EQUIVALENCE (B(1),A(1)), (C(1),A(11))
      B = (/1,2,3,4,5,6,7,8,9,10/)
      C = B + 10
      PRINT *, LOC(B(1)) ==  LOC(A(1))
      PRINT *, LOC(C(1)) ==  LOC(A(11))
      PRINT *, LOC(A(16)) == LOC(C(6))
      PRINT *, 'A(16) = ', A(16), '  C(6) = ', C(6)
      END
