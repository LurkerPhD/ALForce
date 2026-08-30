C gap_call_extra_args_variant — caller passes 4 actuals to a 2-arg
C subroutine (surplus TWO, no CHARACTER involved).
C Source family: benchmarks/MYSTRAN/Source/LK9/L91/WRITE_ELEM_STRAINS.f90
C   (implicit-interface surplus actuals are legal and ignored at runtime).
C Discriminating variant: the callee signature is padded to the global
C max ABI slot count (4), so a per-call-site "fix" that truncates or
C drops surplus actuals down to the declared formal count (2) would emit
C fewer args than the padded signature and fail to compile.  Only the
C authoritative fix — call_arg_counts counting the slots each call site
C really emits and the callee signature being padded to that max — passes.
      SUBROUTINE GAP_MAIN
      IMPLICIT NONE
      INTEGER :: A
      A = 5
      CALL CALLEE2(1, 2, A, 4)
      PRINT *, 'GAP OK'
      RETURN
      END
