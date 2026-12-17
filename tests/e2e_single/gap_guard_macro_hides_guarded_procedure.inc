C Companion include for gap_guard_macro_hides_guarded_procedure.F
C
C Mirrors benchmark/029-netcdf-fortran/nf_test/tests.inc: an include guard
C defines macros, and sibling declarations use those macros.
#ifndef GAP_GUARD_INC
#define GAP_GUARD_INC
#define GAP_MAX_RANK 3
#define GAP_NVARS 136
#endif
      LOGICAL GAP_VERBOSE
      CHARACTER*(2+GAP_MAX_RANK) GAP_VAR_NAME(GAP_NVARS)
      DOUBLEPRECISION GAP_HASH
