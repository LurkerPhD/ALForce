! gap_derived_char_len_use_param_variant — BD_EIGRL.f90 analogue: the
! CONVERTED subroutine writes 'LANCZOS' into the derived-type member
! eig_params%method.  The struct layout sub.cpp compiles against comes from
! ModuleUsePass's external snapshot of the native var_eig_mod; under the
! proxy fix the members collapse to fstring<1>, so the native-Fortran reader
! (driver.f90) reads 'L' + 'M' + 'D' + 'Y' instead of 'LANCZOS'.
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1A-BD/BD_EIGRL.f90
!   EIG_METH      = 'LANCZOS'
!   EIG_PARAMS(I_SUB)%METHOD = EIG_METH
subroutine set_eig_params()
  use var_eig_mod, only: eig_params
  implicit none
  eig_params%method       = 'LANCZOS'
  eig_params%norm         = 'MASS'
  eig_params%lap_mat_type = 'DGB'
  eig_params%vecs         = 'Y'
  eig_params%sid          = 5
end subroutine set_eig_params
