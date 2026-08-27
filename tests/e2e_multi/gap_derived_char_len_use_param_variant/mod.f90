! gap_derived_char_len_use_param_variant — NATIVE module defining the derived
! type (MODEL_STUF.f03 analogue) whose CHARACTER members use
! LEN=JCARD_LEN, imported via USE from var_scontr_mod.  This file stays
! native Fortran, so ModuleUsePass scans it as an EXTERNAL module: its struct
! body (with the member lengths) is what the converted sub.cpp compiles
! against — the exact MODEL_STUF split in the MYSTRAN mixed build.
module var_eig_mod
  use var_scontr_mod, only: JCARD_LEN
  implicit none
  type :: eig_params_type
     character(len=JCARD_LEN) :: method = ' '
     character(len=JCARD_LEN) :: norm = 'MASS'
     character(len=JCARD_LEN) :: lap_mat_type = 'DPB'
     character(1)             :: vecs = 'Y'
     integer                  :: sid = 0
  end type eig_params_type
  type(eig_params_type) :: eig_params
end module var_eig_mod
