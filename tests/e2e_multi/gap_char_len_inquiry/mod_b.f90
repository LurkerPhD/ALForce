! gap_char_len_inquiry — external (unconverted) module declaring a CHARACTER
! variable whose length is a LEN() inquiry over another module's CHARACTER
! variable.  Stays native Fortran in the mixed build, mirroring
! CC_OUTPUT_DESCRIBERS.f90 (which is never converted in the MYSTRAN edd loop).
!
! The declared length is 8 (LEN(cc_cmd) where cc_cmd is CHARACTER(8)), but
! deepf2c's native-module scanner maps it to f2c::fstring<1>.
module mod_b
  use mod_a, only: cc_cmd
  implicit none
  character(len(cc_cmd)) :: stre_opt = 'VONMISES'
end module mod_b
