C e2e: Fortran preprocessor conditionals are inherited verbatim into the
C generated C++, so the C++ preprocessor cuts the SAME branch gfortran does.
C
C The fixture defines ONE macro and leaves two undefined, so the tuple it
C prints is a function of which branch each conditional selects.  The old
C converter evaluated (or flattened) the groups -- both bodies ran, the last
C assignment won -- and printed a different tuple than the reference:
C
C   reference (gfortran -cpp)    42  11   6   1
C   flattened generated code      7  11   6   1   (both bodies, last wins)
C
C The third conditional is one the transpiler CANNOT decide (an undefined
C identifier compared numerically: the C preprocessor reads it as 0, so
C `0 > 1` is false).  It must be kept whole WITH its `#endif`.
C
C The two `#if defined(_OPENMP)` guards sit in COLUMN 1 of a FIXED-format
C source -- the shape that used to be lexed as ordinary source (the `#` read
C as column 6, `fined(_OPENMP)`), and whose `#endif` was swallowed by the
C removed evaluator, leaving `unterminated #if`.  Both failures are BUILD
C failures here: a swallowed `#endif` cannot be compiled, and a truncated
C directive loses its guard entirely.
      PROGRAM CGCOND
      INTEGER V, W, U, NTH
#define F2C_COND_MACRO
#ifdef F2C_COND_MACRO
      V = 42
#else
      V = 7
#endif
#ifdef F2C_COND_UNDEF
      W = 99
#else
      W = 11
#endif
#if F2C_COND_NUM > 1
      U = 5
#else
      U = 6
#endif
#if defined(_OPENMP)
      USE OMP_LIB
#endif
      NTH = 1
#if defined(_OPENMP)
      NTH = OMP_GET_NUM_THREADS()
#endif
      WRITE(*,'(4I4)') V, W, U, NTH
      END
