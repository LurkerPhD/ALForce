! gap_derived_char_len_use_param — MODEL_STUF.f03 analogue: the derived
! type's CHARACTER members use LEN=JCARD_LEN, where JCARD_LEN is imported
! via USE from another external module.  This file is converted to C++
! (its generated mod.h is consumed by sub.cpp) while the actual module is
! compiled from this Fortran source in the mixed build — exactly how
! MODEL_STUF.h is generated but MODEL_STUF.f03 is compiled natively.
!
! alforce cannot resolve the USE-imported length symbol inside the
! derived-type member declaration, so every member degrades from
! CHARACTER(LEN=16) to f2c::fstring<1>.  The struct layout shifts (the
! whole member sequence collapses) and no longer matches the native
! Fortran layout of the same type.
module gap_eig_params_mod
  use gap_scontr_mod, only: JCARD_LEN
  implicit none
  type :: eig_params_type
     character(len=JCARD_LEN) :: method = ' '
     character(len=JCARD_LEN) :: norm = 'MASS'
     character(len=JCARD_LEN) :: lap_mat_type = 'DPB'
     character(1)             :: vecs = 'Y'
     integer                  :: sid = 0
     integer                  :: n1 = 0
     integer                  :: n2 = 0
  end type eig_params_type
  type(eig_params_type), allocatable :: eig_params(:)
end module gap_eig_params_mod
