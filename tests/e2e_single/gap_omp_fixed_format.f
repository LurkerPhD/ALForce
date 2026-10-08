C CODEGEN_CHECK
C
C gap_omp_fixed_format — the FIXED-form sentinels (`c$omp`, `*$omp`) must
C survive preprocessing and lexing as directives.
C
C A fixed-form line whose column 1 holds `c`, `C` or `*` is a comment, and
C `src/steps/step2_preproc.py` (_analyze_fixed_line) DROPPED it there —
C before the lexer ever ran — so `c$omp` was gone with no trace.  The
C sentinel has to be recognised ahead of the comment rule (F2018 6.2:
C `c$omp` and `*$omp` are sentinels, and the directive's text is not
C column-sensitive), and the line has to stay in the preprocessor's result
C so a column-6 continuation can still join onto it.
C
C CHECK: HAS #pragma omp parallel
C CHECK: NOT #pragma omp end
      PROGRAM GAPOMPFIX
      INTEGER I
C$OMP PARALLEL
      I = 1
C$OMP END PARALLEL
      WRITE (6, *) I
      END
