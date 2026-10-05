C     Test: Array variable passed to CALL with ENTRY point scope sharing
C
C     Bug: In generated C++, when an array variable is passed as an argument
C     to a subroutine CALL within an ENTRY point, the generator may
C     incorrectly wrap the array name in F2C_ABI_PROC(), producing an
C     invalid symbol like `mcb_` instead of `&mcb` or `.data()`.
C
C     Extracted from: benchmarks/NASTRAN-95/source/mis/sdr1a.f
C     Pattern: INTEGER MCB(7) ... CALL RDTRL(MCB)
C
C     The ENTRY point shares MCB with the parent subroutine. When alforce
C     processes CALL RDTRL(MCB) inside the ENTRY, it may not find MCB in the
C     current scope's local_var_types (since MCB is declared in the parent),
C     and may pass through the `_current_func_call_names` check incorrectly.
C
C     In the original NASRTRAN source, RDTRL is defined in a separate file
C     (mis/rdtrl.f), so alforce treats it as an unknown external subroutine.
C
C     Generated (broken):
C       F2C_ABI_PROC(rdtrl)(reinterpret_cast<void*>(F2C_ABI_PROC(mcb)));
C     Correct:
C       F2C_ABI_PROC(rdtrl)(reinterpret_cast<void*>(&mcb));
C       or
C       F2C_ABI_PROC(rdtrl)(mcb.data());
      SUBROUTINE SDR1A
      INTEGER MCB(7)
C
      RETURN
C
      ENTRY SDR1D
C     =============
      MCB(1) = 5
      MCB(2) = 0
      CALL RDTRL(MCB)
      PRINT *, MCB(2)
      RETURN
      END
      
      SUBROUTINE RDTRL(ARRAY)
      INTEGER ARRAY(7)
      ARRAY(2) = ARRAY(1) * 10
      RETURN
      END
      
      PROGRAM MAIN
      CALL SDR1D
      END
