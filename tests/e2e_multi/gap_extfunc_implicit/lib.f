C     Library: defines functions used by the gap test.
C     This file stays native Fortran; only caller.f is converted to C++.

      INTEGER FUNCTION CFUNC(N)
      INTEGER N
      CFUNC = N + 1
      RETURN
      END

      INTEGER FUNCTION OUTERF(A, B)
      INTEGER A, B
      OUTERF = A + B
      RETURN
      END
