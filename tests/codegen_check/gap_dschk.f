C CODEGEN_CHECK
C CHECK: NOT (&count)
C CHECK: HAS (&count_)
C
C gap_dschk — EQUIVALENCE of a COMMON member named COUNT (intrinsic-name
C collision) emits a reference to an undeclared identifier
C Source: benchmarks/NASTRAN-95/source/mis/dschk.f
C Prod cycle: baseline (dschk)  Failure: BUILD_FAIL
C   dschk.cpp:75:56: error: 'count' was not declared in this scope
C     f2c_integer& ni = *reinterpret_cast<f2c_integer*>(&count);
C
C Root cause: decl_resolution.py appends '_' to the cpp_name of variables
C that collide with intrinsic names (COUNT -> count_; FORTRAN_INTRINSIC_TO_C
C contains COUNT).  COMMON bindings and statement references use cpp_name,
C but lowering/equiv_hir.py builds the EQUIVALENCE primary's address from
C the raw Fortran name (primary_name / line ~1225), so the alias references
C '&count', which is never declared anywhere in the generated .cpp.
C
C The two assertions live at the top of this file; the restatement below is
C prose, not an assertion — f2c_check matches the WHOLE remainder of an
C assertion line as the pattern, so a trailing explanation becomes part of
C the pattern and can never be found.  The pattern also carries its closing
C parenthesis: `&count` alone is a PREFIX of the `&count_` the second
C assertion requires, so `NOT &count` beside `HAS &count_` is unsatisfiable
C and the pair could never both hold.
C
C That went unnoticed because these assertions never ran in the gate — the
C convert-only ctest was excluded from the build batch, so f2c_check.py was
C never invoked and the test was reported PASS unconditionally.  Enabling
C them surfaced it.
      PROGRAM GAPDSCHK
      INTEGER COUNT, NI
      COMMON /BLANK/ EPSIO, COUNT, BETA
      EQUIVALENCE (COUNT, NI)
      COUNT = 5
      NI = NI + 1
      WRITE(6,*) COUNT, NI
      END
