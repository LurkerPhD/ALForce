! gap_derived_char_len_use_param — BD_EIGRL.f90 analogue: the converted
! subroutine writes 'LANCZOS' into the derived-type member
! eig_params(1)%method, using the erroneous f2c::fstring<1> layout from the
! generated mod.h.  The native-Fortran reader (driver.f90, the LINK4.f90
! analogue) then reads the first 16 bytes of the mis-laid-out struct and
! sees 'L' + 'M' + 'D' + 'Y' — the first bytes of METHOD/NORM/
! LAP_MAT_TYPE/VECS — instead of 'LANCZOS'.
!
! Source: benchmarks/MYSTRAN/Source/LK1/L1A-BD/BD_EIGRL.f90
!   EIG_METH      = 'LANCZOS'
!   EIG_PARAMS(I_SUB)%METHOD = EIG_METH
! Prod cycle: L1A-BD/BD_EIGRL  Failure: DIFF
!   103_one_subcase.bdf: *ERROR 4005: ... METHOD IS = LMDY
subroutine set_eig_params()
  use gap_eig_params_mod, only: eig_params
  implicit none
  if (.not. allocated(eig_params)) allocate(eig_params(1))
  eig_params(1)%method       = 'LANCZOS'
  eig_params(1)%norm         = 'MASS'
  eig_params(1)%lap_mat_type = 'DGB'
  eig_params(1)%vecs         = 'Y'
  eig_params(1)%sid          = 5
end subroutine set_eig_params
