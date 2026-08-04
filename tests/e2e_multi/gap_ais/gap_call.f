C gap_ais/gap_call.f — calls DKL(...) as a FUNCTION
C Source: benchmarks/NASTRAN-95/source/mis/triaad.f (reduced)
C
C This unit's call DKL(3,1,1,RR,ZZ) lands "dkl" in the PROJECT-WIDE
C ctx.all_call_targets set.  When lowering the OTHER converted unit
C (gap_ais.f), the guard in _lower_hir_decl sees "dkl" as a call
C target and skips the local variable declaration of DKL in AIS.
C
C gfortran: OK
C deepf2c:  OK (this unit converts cleanly)
C
      SUBROUTINE CALLDKL (RR,ZZ)
      DIMENSION RR(4),ZZ(4)
      X = DKL(3,1,1,RR,ZZ)
      WRITE(*,100) 'DKL=', X
  100 FORMAT(A, F10.4)
      RETURN
      END
