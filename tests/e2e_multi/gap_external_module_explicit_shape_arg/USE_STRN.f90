! gap_external_module_explicit_shape_arg — converted unit: USEs the
! explicit-shape module array STRAIN and passes it whole to a subroutine.
!
! MOD.f90 (defining module) is converted in the SAME pipeline run, so STRAIN
! enters global_symbols as an array (is_array=True) → the whole-array actual
! argument is ABI-classified "array" → lowering emits
! F2C_ABI_MODULE(gap_ext_expl_mod, strain).data().  But the using unit's .h
! declares it as the bare C array f2c_r8 [9] (module_use_pass cross-file
! path) → BUILD_FAIL, mirroring SOLID_STRAIN_OUTPUTS.cpp calling
! PRINCIPAL_3D(STRAIN, ...) with MODEL_STUF.f03 converted in the same run.
      SUBROUTINE USE_STRN ( SUMV )
      USE GAP_EXT_EXPL_MOD, ONLY : STRAIN
      REAL(8) :: SUMV
      STRAIN(1) = 1.0D0
      STRAIN(2) = 2.0D0
      STRAIN(9) = 9.0D0
      CALL PRIN_3D ( STRAIN, SUMV )
      END SUBROUTINE USE_STRN
