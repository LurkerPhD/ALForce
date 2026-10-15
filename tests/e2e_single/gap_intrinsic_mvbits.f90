! gap_intrinsic_mvbits — MVBITS is a STANDARD intrinsic SUBROUTINE
! (F2018 16.9.140); it must lower to the runtime, not be treated as an
! external procedure.
!
! 判别轴 = 标准内建 `MVBITS` 未登记在 `FORTRAN_INTRINSIC_TO_C` /
! `BUILTIN_ARG_STRATEGY`, 因而 `CALL MVBITS(...)` 落到用户过程路径, 合成
! `F2C_ABI_PROC(mvbits)(&from, f2c_arg(0), ...)` —— 该符号没有任何定义
! ⇒ 链接失败 (`undefined reference to mvbits_`)。
! 语料: 012-NASTRAN-95 source/mis/ifp1.f `CALL MVBITS (BLANK,0,32,IWORD,0)`。
!
! 自检断言标准固定的语义: 只有 TO 的 TOPS..TOPS+LEN-1 位被 FROM 的
! FROMPOS..FROMPOS+LEN-1 位替换, TO 其余位不变; LEN=0 不改变任何东西;
! 且 64 位整数的 TO 同样按位复制。
!
! Fortran:  PASS
! alforce:  FAIL (BUILD_FAIL — undefined reference to `mvbits_')

program gap_intrinsic_mvbits
  implicit none
  integer :: to, big, nbad
  integer(kind=8) :: to8

  nbad = 0

  ! (1) the low nibble of 15 into the low nibble of 0
  to = 0
  call mvbits(15, 0, 4, to, 0)
  print *, 'to =', to
  if (to /= 15) nbad = nbad + 1

  ! (2) the same field into a non-zero position; the bits of TO outside
  !     the field must be left alone (all ones except bits 8..11)
  to = -1
  call mvbits(0, 0, 4, to, 8)
  print *, 'to =', to
  if (to /= -3841) nbad = nbad + 1

  ! (3) an 8-bit field moved from one position to another
  to = 0
  call mvbits(255, 0, 8, to, 4)
  print *, 'to =', to
  if (to /= 4080) nbad = nbad + 1

  ! (4) LEN = 0 leaves TO untouched
  to = 12345
  call mvbits(0, 0, 0, to, 0)
  print *, 'to =', to
  if (to /= 12345) nbad = nbad + 1

  ! (5) a 64-bit COPY: FROM and TO share a kind (the standard requires the
  !     same type and kind), while the three positions have their own
  to8 = 0
  call mvbits(15_8, 0, 4, to8, 32)
  print *, 'to8 =', to8
  if (to8 /= 64424509440_8) nbad = nbad + 1

  ! (6) a field taken from a non-zero FROMPOS
  big = 240
  to = 0
  call mvbits(big, 4, 4, to, 0)
  print *, 'to =', to
  if (to /= 15) nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if
end program gap_intrinsic_mvbits
