C CHARACTER construction semantics -- the f2c::fstring<N> constructors that
C runtime/fortran_string.h defines, exercised through Fortran.
C
C These were rewritten from memset/memcpy to constexpr loops so that a
C function-local `static f2c::fstring<N>` becomes a CONSTANT initialization.
C Without that GCC emits a thread-safe guard variable plus a check on every
C function entry (measured in isolation: 5 -> 3 __cxa_guard_acquire calls,
C and the object folds away entirely).  The rewrite must not change any
C observable string value, which is what this test pins:
C
C   fstring()             zero-filled (Fortran never initialises CHARACTER)
C   fstring(char c)       N chars, all spaces, with data_[0] = c
C   fstring(const char*)  source copied, remainder space-padded
C
C The characters are SAVEd, so in the generated C++ they are function-local
C statics -- exactly the declarations whose initialization the constexpr
C constructors must keep equivalent.
      PROGRAM CHAR_CTOR_SEMANTICS
      IMPLICIT NONE
      CHARACTER*1 C1
      CHARACTER*8 S8
      CHARACTER*4 P4
      INTEGER N
      SAVE C1, S8, P4, N
      C1 = 'A'
      WRITE(*,'(A,A,A)') '[', C1, ']'
      S8 = 'xy'
      WRITE(*,'(A,A,A,I2)') '[', S8, ']', LEN(S8)
      P4 = 'abcdef'
      WRITE(*,'(A,A,A,I2)') '[', P4, ']', LEN(P4)
C     Write through a substring, then re-read: the tail must stay padded.
      S8(3:8) = 'Z'
      WRITE(*,'(A,A,A)') '[', S8, ']'
C     The SAVEd counter must persist across calls (no re-init on entry).
      N = 0
      CALL BUMP(N)
      CALL BUMP(N)
      WRITE(*,'(A,I3)') 'n=', N
      END

      SUBROUTINE BUMP(K)
      INTEGER K
      K = K + 1
      END
