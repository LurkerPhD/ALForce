! gap_module_char_array_arg_use_if — module defining a CHARACTER(8)
! explicit-shape array, mirroring SCONTR.f03:
!   CHARACTER(8*BYTE) :: CC_CMD_DESCRIBERS(NCCCD)   ! NCCCD = 31
! Converted to C++ (generates the bare C array symbol
! f2c::fstring<8> F2C_ABI_MODULE(scontr_like, cc_cmd_describers)[31]).
MODULE SCONTR_LIKE
  INTEGER, PARAMETER :: NCCCD = 31
  CHARACTER(LEN=8) :: CC_CMD_DESCRIBERS(NCCCD)
END MODULE SCONTR_LIKE
