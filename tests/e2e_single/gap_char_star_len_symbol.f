C gap_char_star_len_symbol — CHARACTER*(N) with N a USE-imported module
C PARAMETER must resolve to the fixed length, same as CHARACTER(LEN=N).
C
C Fortran:   PASS (LEN(S) prints 5)
C alforce:   FAIL (star-length path silently drops the symbol N and
C            degrades to assumed-length, so LEN(S) prints 1 instead of 5)
      MODULE STARLEN
        INTEGER, PARAMETER :: N = 5
      END MODULE STARLEN
      PROGRAM GAP_CHAR_STAR_LEN_SYMBOL
      USE STARLEN, ONLY: N
      CHARACTER*(N) :: S
      S = 'abc'
      PRINT *, LEN(S)
      END
