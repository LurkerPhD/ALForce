! gap_derived_char_len_use_param — SCONTR.f03 analogue: defines the
! JCARD_LEN PARAMETER used by mod.f90's derived-type members.  Stays native
! Fortran (mirrors SCONTR.f03 staying native in the MYSTRAN pipeline).
module gap_scontr_mod
  implicit none
  integer, parameter :: JCARD_LEN = 16
end module gap_scontr_mod
