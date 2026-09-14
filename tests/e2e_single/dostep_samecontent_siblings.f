C gap_dostep_samecontent_siblings — two DISTINCT DO statements with identical
C control (NASTRAN fbs2 DO 15 K=1,LAST,NBRITM nested in the outer J-loop vs
C DO 55 K=1,LAST,NBRITM at function scope after it).  Round-4 C1's trip-count
C lowering named its per-statement temps (_do_step_/_do_trip_/_do_it_<n>) by a
C hash of the control CONTENT, so both statements share the same <n>.
C dedup_cpp_var_decls (one Fortran function scope) then drops the second
C statement's temp declarations as "duplicates" of the first's — but the first
C statement's decls sit inside the enclosing loop's body block, so the second
C statement's for-header references undeclared temps and the C++ fails to
C compile (fbs2.cpp: '_do_step_28617' was not declared in this scope).
      PROGRAM DOSTEP_SAMECONTENT
      INTEGER I, N, K, CNT, J
      N = 3
      K = 2
      CNT = 0
      DO 35 J = 1, 2
        DO 15 I = 1, N, K
          CNT = CNT + 1
   15   CONTINUE
   35 CONTINUE
C     SAME control as DO 15, at function scope (not nested) — must keep its own
C     trip-count temps.
      DO 55 I = 1, N, K
        CNT = CNT + 1
   55 CONTINUE
      PRINT *, 'CNT=', CNT
      PRINT *, 'I=', I
      END
