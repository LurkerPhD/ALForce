! gap_module_char_array_index — module 定义定长字符串数组 + 数值数组对照。
! 来源: benchmarks/MYSTRAN/Source/Modules/MODEL_STUF.f03 (ETYPE/ELMTYP 字符数组,
! NUM_SEi 数值数组) — 本文件对应 MODEL_STUF 的角色 (module, mixed build 保持 native Fortran)。
MODULE GAP_M
  IMPLICIT NONE
  INTEGER :: NUM_SEI(3) = (/ 1, 2, 3 /)
  CHARACTER(LEN=8) :: ELMTYP(3) = (/'BAR     ','BEAM    ','BUSH    '/)
END MODULE GAP_M
