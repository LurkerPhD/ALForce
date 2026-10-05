! gap_external_module_explicit_shape_arg — USE-imported EXPLICIT-SHAPE
! (non-ALLOCATABLE) module array passed as a whole-array actual argument.
!
! Source: benchmarks/MYSTRAN/Source/LK9/L92/SOLID_STRAIN_OUTPUTS.f90
!   USE MODEL_STUF, ONLY : STRAIN, TYPE
!   ...
!   CALL PRINCIPAL_3D ( STRAIN, PRINCIPAL_STRAIN, MEAN, VONMISES, SIG_OCT, TAU_OCT )
! Prod cycle: EIG_LANCZOS_ARPACK_ADAPTIVE  Failure: BUILD_FAIL
!   SOLID_STRAIN_OUTPUTS.cpp:36: error: request for member 'data' in
!     '__model_stuf_MOD_strain', which is of non-class type 'f2c_r8 [9]'
!
! Root cause: the defining module (MODEL_STUF, REAL(DOUBLE) :: STRAIN(9)) stays
! native Fortran, so module_use_pass._collect_external_module_vars scans its
! source file and maps the explicit-shape array to a bare C array type
! (extern f2c_r8 F2C_ABI_MODULE(model_stuf, strain)[9]; in the using unit's
! .h).  But call_hir._build_call_args lowers a whole-array actual argument to
! CppDataRef → F2C_ABI_MODULE(model_stuf, strain).data() — a bare C array has
! no .data() member → g++ BUILD_FAIL.
!
! (Distinct from gap_module_array_explicit_shape: that case is an ALLOCATABLE
! / deferred-shape array → descriptor + .base() + runtime CRASHED, already
! fixed.  This explicit-shape variant never takes the descriptor path, so the
! extern bare-array type meets the .data() call and fails to compile.)
!
! Fortran:   PASS (prints GAP_SELFCHECK_PASS)
! alforce:   FAIL (BUILD_FAIL — .data() on non-class type 'f2c_r8 [9]')
      MODULE GAP_EXT_EXPL_MOD
      REAL(8) :: STRAIN(9)
      END MODULE GAP_EXT_EXPL_MOD
