c gap_unknown_callee_char_len — fallback forward declaration undercounts the
c hidden CHARACTER length slot of an unknown-callee call (cross-file trigger).
c
c Source: benchmarks/NASTRAN-95/source/mds/btstrp.f (CALL GET_ENVIRONMENT_VARIABLE)
c Prod cycle: mds/btstrp   Failure: BUILD_FAIL
c
c Root cause: ForwardDeclPass._count_call_args() decides whether a CHARACTER
c actual argument adds a hidden length slot by resolving gs.get(arg) WITHOUT
c setting the current unit to the scanned unit.  CallABIClassifierPass leaves
c gs._current_unit pointing at the LAST unit of the conversion, so when this
c unit (file A) is not last, ENVV does not resolve to a CppStringType and the
c hidden length slot is omitted from the fallback decl:
c     f2c_real get_environment_variable_(void*, void*, void*);   (3 slots)
c while call_hir.py still emits the hidden length at the call site:
c     get_environment_variable_(f2c_arg("PATH"), envv.data(), &lenvv,
c                               reinterpret_cast<void*>(512));   (4 args)
c -> g++ "too many arguments" BUILD_FAIL.
c
c File B (gap_unknown_callee_char_len_b.f) sorts after this file so B's unit
c is the last one processed and becomes the stale _current_unit when
c ForwardDeclPass runs — the cross-file trigger.  Both files must be
c converted (see f2c_convert.txt).
c
c NOTE: the assertion is deliberately environment-independent.  Printing the
c raw LENVV would compare the length of $PATH captured at two different
c pipeline stages (runner caches the Fortran reference WITHOUT the Intel env,
c ctest runs the C++ WITH the injected Intel PATH), so the value differs by
c environment, not by transpiler correctness.  Asserting LENVV > 0 checks
c that the hidden CHARACTER length slot was passed correctly (compile-time
c proof: too few slots is a BUILD_FAIL) while keeping the run-time output
c stable across machines/shells.
      SUBROUTINE GAP_UNKNOWN_CALLEE_CHAR_LEN_A
      CHARACTER*512 ENVV
      INTEGER LENVV
      CALL GET_ENVIRONMENT_VARIABLE('PATH', ENVV, LENVV)
      IF (LENVV .GT. 0) THEN
          PRINT *, 'PASS: gap_unknown_callee_char_len'
      ELSE
          PRINT *, 'FAIL: PATH not set'
      END IF
      END
