! gap_use_external_len_param_char — external (unconverted) module defining a
! CHARACTER PARAMETER used as the LEN specifier of a local character
! variable, mirroring SCONTR.f03 (CHARACTER(31*BYTE), PARAMETER ::
! BLNK_SUB_NAM = ' ') staying native while ELMGM1.f90 is converted.
module gap_len_mod
  implicit none
  character(31), parameter :: blnk_sub_nam = ' '
end module gap_len_mod
