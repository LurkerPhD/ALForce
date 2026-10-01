C     ADJUSTR must pad the LEFT with blanks, not with the bytes the
C     result object happened to be initialized with.
C
C     `f2c::fstring<N>`'s default constructor is deliberately ZERO-filled
C     (fortran_string.h: "For a CHARACTER variable, zeros match Fortran's
C     typical behavior"), so anything the result does not explicitly write
C     is a NUL byte, and WRITE prints those NULs:
C
C         ADJUSTR('ab') in CHARACTER*10   gfortran: [        ab]
C                                         deepf2c:  [^@^@^@^@^@^@^@^@ab]
C
C     ADJUSTL is its mirror and already emits the padding loop; ADJUSTR
C     copied only the non-blank part.  The test that would have caught it
C     sits in tests/e2e_single/adjustl.f with both ADJUSTR lines commented
C     out, so the intrinsic had no coverage at all.
C
C     Every shape ADJUSTR is emitted with is exercised: an fstring<N>
C     variable, an addressable substring and a TRIM expression (both
C     std::string results), and a nested ADJUSTL.  gfortran is the oracle,
C     and the brackets make the padding visible — a result that dropped the
C     padding instead would also be caught, because the width is fixed by
C     the declaration.
      PROGRAM ADJRPAD
      IMPLICIT NONE
      CHARACTER*10 A, B, C, D, E
      A = 'ab'
      A = ADJUSTR(A)
      WRITE (*,20) '[', A, ']'
      B = 'cd'
      B = ADJUSTR(B(1:2))
      WRITE (*,20) '[', B, ']'
      D = '  gh  '
      C = ADJUSTR(TRIM(D))
      WRITE (*,20) '[', C, ']'
      E = '  ij'
      E = ADJUSTR(ADJUSTL(E))
      WRITE (*,20) '[', E, ']'
   20 FORMAT (A,A,A)
      END
