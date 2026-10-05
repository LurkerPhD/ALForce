C gap_ais_2.f — Source: benchmarks/NASTRAN-95/source/mis/ais.f (+ dkl.f, triaad.f)
C Production cycle: mis/ais   Failure: BUILD_FAIL
C Fortran:   passes (compiles and runs, exit 0)
C alforce:   fails (generated C++ references undeclared 'dkl')
C
C =====================================================================
C GAP
C =====================================================================
C AIS declares DKL as a local DOUBLE PRECISION variable.  In the full
C NASTRAN project, mis/triaad.f calls DKL(...) as a FUNCTION.  When
C converting the whole project, the generated C++ for AIS drops the local
C declaration of DKL, so it fails to compile:
C
C     ais.cpp:66:5: error: 'dkl' was not declared in this scope;
C                     did you mean 'gkl'?
C
C =====================================================================
C ROOT CAUSE (semantic authority = the unit's own declaration)
C =====================================================================
C _lower_hir_decl (src/lowering/stmt_hir.py) skips a variable declaration
C when the name is a function call target:
C
C     # Skip names that are used as function call targets in this unit
C     if vname in ctx.all_call_targets:
C         continue
C
C but ctx.all_call_targets is accumulated across ALL units of the WHOLE
C project (_survey_units, src/passes/lower_to_cppir.py), while the comment
C says "in this unit".  A per-unit map (_per_unit_call_targets) is already
C computed in _survey_units but never threaded into LowerContext, so the
C guard sees other units' call targets.
C
C The unit's own DOUBLE PRECISION declaration + variable usage in AIS is
C the semantic authority: DKL must be declared as a local of AIS.
C
C The caller is deliberately placed in a DIFFERENT unit of the SAME file:
C a proxy fix that scopes the guard to the FILE (not the unit) would still
C drop DKL here (the file's call targets include dkl from CALLDKL) and the
C test stays red — forcing the correct per-unit fix.
C
C gfortran: OK
C alforce:  FAIL (BUILD_FAIL)
C
      REAL FUNCTION AIS (NP,I,L,RR,ZZ)
      DOUBLE PRECISION DKL, GKL, ZERO, R(4)
      DIMENSION RR(4),ZZ(4)
      DATA ZERO / 0.0D0 /
      DKL = ZERO
      GKL = ZERO
      DKL = DKL + GKL
      AIS = DKL
      RETURN
      END
C
      DOUBLE PRECISION FUNCTION DKL (NP,I,L,R,Z)
      DIMENSION R(4),Z(4)
      DKL = 0.0D0
      RETURN
      END
C
      SUBROUTINE CALLDKL (RR,ZZ)
      DIMENSION RR(4),ZZ(4)
      DOUBLE PRECISION DKL, X
      X = DKL(3,1,1,RR,ZZ)
      WRITE(*,100) 'DKL=', X
  100 FORMAT(A, F10.4)
      RETURN
      END
C
        program main
        real rr(4), zz(4), r
        rr(1) = 1.0
        rr(2) = 2.0
        rr(3) = 2.0
        rr(4) = 1.0
        zz(1) = 0.0
        zz(2) = 0.0
        zz(3) = 1.0
        zz(4) = 1.0
        r = ais(4, 1, 1, rr, zz)
        write (*,100) 'AIS=', r
        call calldkl(rr,zz)
  100   format(A, F20.10)
        end
