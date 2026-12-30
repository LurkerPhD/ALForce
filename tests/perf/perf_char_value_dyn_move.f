C PERF_REPRO: dynamic-length CHARACTER expressions (REPEAT / deferred
C function result) passed directly as CHARACTER(LEN=*) actual arguments
C (jsonfortran jf_test_36 test_36 / ucs4_join_default memmove hotspot).
C
C Mechanism: f2c::fstring_dyn(f2c::char_value(rvalue)) previously copied
C the dynamic string into a temporary std::string and fstring_dyn copied
C it back into a fresh heap buffer, adding two redundant O(N) memmoves
C per call.
      MODULE M_CHAR_DYN_MOVE
      IMPLICIT NONE
      CONTAINS
      FUNCTION MAKE_STR(N, CH) RESULT(RES)
      INTEGER, INTENT(IN) :: N
      CHARACTER(LEN=1), INTENT(IN) :: CH
      CHARACTER(LEN=:), ALLOCATABLE :: RES
      RES = REPEAT(CH, N)
      END FUNCTION MAKE_STR

      INTEGER FUNCTION CONSUME_STR(S) RESULT(K)
      CHARACTER(LEN=*), INTENT(IN) :: S
      INTEGER :: L
      L = LEN(S)
      K = L + IACHAR(S(1:1)) + IACHAR(S(L:L))
      END FUNCTION CONSUME_STR
      END MODULE M_CHAR_DYN_MOVE

      PROGRAM PERF_CHAR_VALUE_DYN_MOVE
      USE M_CHAR_DYN_MOVE
      IMPLICIT NONE
      INTEGER, PARAMETER :: NLEN = 65536, NREP = 3000
      CHARACTER(LEN=1) :: C1, C2
      INTEGER :: REP, TOTAL

      TOTAL = 0
      DO REP = 1, NREP
        C1 = ACHAR(97 + MOD(REP, 26))
        C2 = ACHAR(65 + MOD(REP, 26))
        TOTAL = TOTAL + CONSUME_STR(REPEAT(C1, NLEN))
        TOTAL = TOTAL + CONSUME_STR(MAKE_STR(NLEN, C2))
      END DO
      PRINT '(I12)', TOTAL
      END PROGRAM PERF_CHAR_VALUE_DYN_MOVE
