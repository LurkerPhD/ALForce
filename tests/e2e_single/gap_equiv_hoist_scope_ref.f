C gap_equiv_hoist_scope_ref.f — Source: benchmarks/NASTRAN-95/source/mis/qhbdy.f
C NEEDS_FNO_AUTOMATIC
C Production cycle: qhbdy   Failure: BUILD_FAIL
C Fortran:   OK (gfortran/ifort compile & run, exit 0, prints 3 9)
C deepf2c:   FAIL (generated C++ does not compile:
C            'iflag' was not declared in this scope)
C
C Root cause: two EQUIVALENCE groups bridge through CARD:
C   EQUIVALENCE(IFLAG,CARD(1))      -- IFLAG scalar + CARD(7) array
C   EQUIVALENCE(GRIDS(1),CARD(4))   -- GRIDS(4) array anchored inside CARD
C With -fno-automatic every local becomes implicitly SAVE.  The
C EQUIVALENCE buffer is hoisted to file scope (alignas(16) static char
C _f2c_equiv_iflag[28]), but the GRIDS array view's anchor expression
C references the function-local reference alias `iflag`:
C   static auto grids = f2c::arr<...>(reinterpret_cast<char*>(&iflag) + ...);
C `iflag` itself is a reference alias (f2c_integer& iflag = ...) declared
C INSIDE the function body (no storage carrier of its own, so it is not
C hoisted), while `grids` is hoisted to file scope -> 'iflag' was not
C declared in this scope.  Without --fno-automatic both stay local and
C compile fine.
C
C NEEDS_FNO_AUTOMATIC: the hoist-to-file-scope path only triggers under
C implicit SAVE (-fno-automatic); without it the bug does not reproduce.
      SUBROUTINE GAPX
      INTEGER CARD(7), GRIDS(4), IFLAG
      EQUIVALENCE(IFLAG,CARD(1))
      EQUIVALENCE(GRIDS(1),CARD(4))
      CARD(1) = 3
      CARD(4) = 9
      GRIDS(2) = 7
      PRINT *, IFLAG, GRIDS(1)
      END
      PROGRAM GAP_EQUIV_HOIST_SCOPE_REF
      CALL GAPX
      END
