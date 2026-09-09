C gap_dostep_entry_tail — ENTRY subroutine whose label-copied tail shares one
C generated function with the entry's own IF-wrapped runtime-step DO (NASTRAN
C ENTRY label-copy pattern).  Round-4 corrective #2 keyed the trip-count temp
C counter to LowerContext, which is REBUILT at the entry-section / label-copy
C boundary — so the entry section's DO and the copied tail's DO (same runtime
C step) both emit _do_<1> into the ONE child() function.  dedup_cpp_var_decls
C folds the tail's redeclarations as duplicates of the IF-block's (closed C++
C scope) and the generated C++ fails to compile: '_do_step_1' was not declared.
      SUBROUTINE PARENT(N, CNT, FLAG)
      INTEGER N, CNT, FLAG, I, K
      K = 2
      CNT = 0
      GOTO 100
      ENTRY CHILD(N, CNT, FLAG)
      K = 3
      IF (FLAG .GT. 0) THEN
        DO I = 1, N, K
          CNT = CNT + 1
        END DO
      END IF
      GOTO 100
      RETURN
  100 DO I = 1, N, K
        CNT = CNT + 1
      END DO
      RETURN
      END

      program main
        integer cnt
        cnt = 0
        call parent(3, cnt, 0)
        print *, 'CNT=', cnt
        cnt = 0
        call child(3, cnt, 1)
        print *, 'CNT=', cnt
      end
