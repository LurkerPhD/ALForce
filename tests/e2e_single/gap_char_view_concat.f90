! gap_char_view_concat.f90 — concatenating a CHARACTER(LEN=*) dummy argument
! with string literals via the Fortran `//` operator.
!
! Source: benchmarks/MYSTRAN/Source/UTIL/SURFACE_FIT.f90
! EDD cycle: SURFACE_FIT  Failure: BUILD_FAIL
!   build_mystran/bisect_logs/023.log
!
! Root cause:
!   SUBROUTINE SURFACE_FIT ( ..., MESSAGE, ... )
!     CHARACTER(LEN=*), INTENT(IN) :: MESSAGE
!     ...
!     WRITE(OUNT(2),'(A)') ' DEBUG 175 results from subr SURFACE_FIT'//MESSAGE//':'
!
! alforce lowers the assumed-length dummy to f2c::fstring_view and emits the
! concatenation as
!     std::string(" DEBUG 175 results from subr SURFACE_FIT") + message + std::string(":")
!
! f2c::fstring_view (unlike fstring<N>, the fixed-length CHARACTER*n lowering)
! has NO operator+ overloads, so `std::string + fstring_view` and
! `fstring_view + std::string` fail to compile:
!     error: no match for 'operator+' (operand types are 'std::string'
!            and 'f2c::fstring_view')
!
! This test exercises all three concatenation orders that mix an
! assumed-length dummy with literals:
!     'A:' // MSG // ':B'   →  std::string("A:") + msg + std::string(":B")
!     MSG // ':B'           →  msg + std::string(":B")
!     'X' // MSG // 'Y'     →  std::string("X") + msg + std::string("Y")
! Each emits the un-compilable fstring_view concat.
!
! Fortran:   PASS (compiles & runs; self-check prints GAP PASS x3)
! alforce:   FAIL (CPP_BUILD_FAIL — fstring_view has no operator+)
      PROGRAM GAP_CHAR_VIEW_CONCAT
      CALL SUB1 (1, 'hello')
      CALL SUB2 ('world')
      END

      SUBROUTINE SUB1 ( JSUB, MSG )
      IMPLICIT NONE
      INTEGER, INTENT(IN) :: JSUB
      CHARACTER(LEN=*), INTENT(IN) :: MSG
      CHARACTER(LEN=40) :: OUT
      OUT = 'A:'//MSG//':B'
      IF (OUT(1:8) == 'A:hello:') THEN
         PRINT *, 'GAP PASS case1'
      ELSE
         PRINT *, 'GAP FAIL case1 got=', TRIM(OUT)
      ENDIF
      OUT = MSG//':B'
      IF (OUT(1:7) == 'hello:B') THEN
         PRINT *, 'GAP PASS case2'
      ELSE
         PRINT *, 'GAP FAIL case2 got=', TRIM(OUT)
      ENDIF
      END SUBROUTINE SUB1

      SUBROUTINE SUB2 ( MSG )
      IMPLICIT NONE
      CHARACTER(LEN=*), INTENT(IN) :: MSG
      CHARACTER(LEN=40) :: OUT
      OUT = 'X'//MSG//'Y'
      IF (OUT(1:7) == 'XworldY') THEN
         PRINT *, 'GAP PASS case3'
      ELSE
         PRINT *, 'GAP FAIL case3 got=', TRIM(OUT)
      ENDIF
      END SUBROUTINE SUB2
