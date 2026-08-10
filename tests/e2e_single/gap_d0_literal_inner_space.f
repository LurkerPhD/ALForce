C gap_d0_literal_inner_space.f — Source: benchmarks/NASTRAN-95/source/mis/cnstdd.f
C Production cycle: cnorm1   Failure: DIFF (root cause actually cnstdd.cpp)
C
C Pattern: a DOUBLE PRECISION literal with inner spaces
C          "3.1415 92653 58979 32384 62643 D0" is lowered by deepf2c to a
C          C++ FLOAT literal ("...f" suffix), losing precision.  The same
C          literal without inner spaces ("3.141592653589793238462643D0")
C          is lowered correctly to a C++ double literal ("...E0").
C          The precision loss flips DPI .GT. pi from false to true.
C          In NASTRAN this corrupted /CONDAD/ (DPi etc.), flipping the
C          Sturm count in benchmark D03-02-1A (2 -> 3 ROOTS BELOW).
C
C Fortran:   PASS (DPI == pi, prints 0)
C deepf2c:   DIFF (DPI becomes float pi, prints 1)
      PROGRAM GAP_D0_LITERAL_INNER_SPACE
      DOUBLE PRECISION DPI
      INTEGER N
      DPI = 3.1415 92653 58979 32384 62643 D0
      N = 0
      IF (DPI .GT. 3.141592653589793238462643D0) N = 1
      PRINT *, N
      END
