! contains_char_auto_len_result — a CONTAINS (internal) function whose result
! is a CHARACTER of AUTOMATIC length (the length specifier is a run-time
! value: a dummy, a host local, or an inquiry), used in an expression.
!
! gfortran's own resolver states the rule the classifier must follow: '*' is
! permitted for dummy arguments, named constants, EXTERNAL function results
! and ALLOCATE objects, while "internal function results and results of
! module procedures are not on this list, ergo, not permitted"
! (gcc/fortran/resolve.cc).  An internal function result therefore can never
! be ASSUMED-length; a non-constant specifier means AUTOMATIC length — a
! run-time value fixed once, at procedure entry.  The object that carries
! those semantics in this compiler is the automatic-length local
! (``f2c::fstring_dyn v; v.resize(<len-expr>);``), which is exactly what a
! ``CHARACTER(LEN=<run-time expr>)`` body-local declaration lowers to.
!
! Emitting the assumed-length MARKER on the lambda's return type instead
! renders ``f2c::fstring<-1>`` — not an instantiable type — and the build
! fails with
!     error: size '18446744073709551615' of array exceeds maximum object size
!     error: no matching function for call to 'f2c::arr<f2c::fstring<-1>, 1>::arr(...)'
!
! Fortran:   PASS (prints PASS: contains_char_auto_len_result)
! alforce:   PASS
!
! Three shapes of specifier are covered: (a) an integer DUMMY, (b) a bare
! host-local INTEGER, and (c) a ``LEN(<host character>)`` inquiry.  Each
! result is written through a substring — the shape that needs the length to
! be fixed BEFORE the first use — and then compared in an expression.
      PROGRAM MAIN
      IMPLICIT NONE
      INTEGER :: NHOST
      CHARACTER(LEN=3) :: CHOST
      CHARACTER(LEN=4) :: RA
      CHARACTER(LEN=4) :: RB
      CHARACTER(LEN=4) :: RC

      NHOST = 4
      CHOST = 'abc'

      RA = F(4)
      RB = G()
      RC = H()

      IF (RA == 'abcd' .AND. RB == 'efgh' .AND. RC == 'abcd') THEN
         WRITE(*,'(A)') 'PASS: contains_char_auto_len_result'
      ELSE
         WRITE(*,'(A)') 'FAIL: contains_char_auto_len_result'
      END IF

      CONTAINS

      FUNCTION F(K)
      INTEGER, INTENT(IN) :: K
      CHARACTER(LEN=K) :: F
      INTEGER :: I
      F = ''
      DO I = 1, K
         F(I:I) = CHAR(I + 96)
      END DO
      END FUNCTION F

      FUNCTION G()
      CHARACTER(LEN=NHOST) :: G
      INTEGER :: I
      G = ''
      DO I = 1, NHOST
         G(I:I) = CHAR(I + 100)
      END DO
      END FUNCTION G

      FUNCTION H()
      CHARACTER(LEN=LEN(CHOST) + 1) :: H
      INTEGER :: I
      H = ''
      DO I = 1, LEN(CHOST) + 1
         H(I:I) = CHAR(I + 96)
      END DO
      END FUNCTION H

      END PROGRAM MAIN
