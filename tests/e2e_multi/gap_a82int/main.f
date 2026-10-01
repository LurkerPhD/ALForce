C gap_a82int - cross-file #include must carry the deep subdirectory
C Source: benchmarks/NASTRAN-95/source/mis/a82int.f  (CALL NA12IF)
C Prod cycle: mis/a82int  Failure: BUILD_FAIL
C CODEGEN_CHECK
C
C deepf2c emits "#include \"na12if.h\"" (bare stem) even though na12if.f
C lives in the deep/ subdirectory.  In the incremental NASTRAN build only
C PASS+WIP headers are placed in the build dir, so an unconverted callee's
C header is reachable only through the -I<cpp_candidates> search path.
C The include must be subdir-qualified:
C     #include "deep/na12if.h"
C
C The generated include path is verified by check_cross_file_include.py.
      PROGRAM GAP_A82INT
      REAL A(2)
      INTEGER N, INT
      A(1) = 1.0
      A(2) = 2.0
      N = 4
      INT = 0
      CALL NA12IF (A, N, INT)
      PRINT *, 'INT=', INT
      END
