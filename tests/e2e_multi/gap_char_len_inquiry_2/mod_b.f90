! gap_char_len_inquiry_2 — converted module declaring a CHARACTER variable
! whose length is a LEN() inquiry over another CONVERTED module's CHARACTER
! array variable, mirroring CC_OUTPUT_DESCRIBERS.f90 (CHARACTER(LEN(CC_CMD_
! DESCRIBERS)) :: STRE_OPT with CC_CMD_DESCRIBERS an array from SCONTR).
!
! The declared length is 8 (LEN(cc_cmd) where cc_cmd is CHARACTER(8) — LEN()
! of an array yields the element length), but in full-project conversion the
! cross-file USE path reads the pre-CharLenResolutionPass snapshot and maps
! it to f2c::fstring<1>.
module mod_b
  use mod_a, only: cc_cmd
  implicit none
  character(len(cc_cmd)) :: stre_opt = 'VONMISES'
end module mod_b
