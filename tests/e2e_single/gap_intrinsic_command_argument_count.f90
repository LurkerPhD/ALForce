! gap_intrinsic_command_argument_count — COMMAND_ARGUMENT_COUNT() is a
! STANDARD intrinsic (F2018 16.9.50); it must lower to the runtime, not be
! treated as an external procedure.
!
! 判别轴 = 标准内建 `COMMAND_ARGUMENT_COUNT` 未登记在 `FORTRAN_INTRINSIC_TO_C`,
! 因而 `_convert_call_expr` 不给它 `is_intrinsic`, 调用落到用户过程路径,
! 合成 `F2C_ABI_PROC(command_argument_count)()` —— 一个没有任何定义的符号
! ⇒ 链接失败 (`undefined reference to command_argument_count_`)。
! 语料: 015-wannier90 src/{io,w90chk2chk,w90spn2spn}.F90 用它取参数个数。
!
! 自检不依赖传入的参数: 它断言标准固定的两条性质 —— 结果非负, 且与
! gfortran 的扩展拼写 `IARGC()`(运行时的同一份 argv)给出一致的答案。
!
! Fortran:  PASS
! alforce:  FAIL (BUILD_FAIL — undefined reference to `command_argument_count_')

program gap_intrinsic_command_argument_count
  implicit none
  integer :: n, m, nbad

  nbad = 0
  n = command_argument_count()
  m = iargc()
  print *, 'command_argument_count() =', n
  if (n < 0) nbad = nbad + 1
  if (n /= m) nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if
end program gap_intrinsic_command_argument_count
