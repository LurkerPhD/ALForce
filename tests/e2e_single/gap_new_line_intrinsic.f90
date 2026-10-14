! gap_new_line_intrinsic — NEW_LINE(C) is a standard intrinsic returning the
! one-character record-ending character; it must lower to the runtime, not be
! treated as an external procedure.
!
! 判别轴 = 标准内建 `NEW_LINE` 未登记在 `FORTRAN_INTRINSIC_TO_C` /
! `CHARACTER_RESULT_INTRINSICS` / `INTRINSIC_NAMES`, 因而被当作**外部过程**
! 合成 `F2C_ABI_PROC(new_line)(...)`, 而该符号没有定义 ⇒ 链接失败。语料
! (016-json-fortran) 在多操作数拼接里用它 (`... // new_line('a') // ...`)。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! alforce:   FAIL (BUILD_FAIL — undefined reference to `new_line_')

program gap_new_line_intrinsic
  implicit none
  character(len=1) :: s
  s = new_line('a')
  ! ASCII LF is the record-ending character gfortran emits for new_line.
  if (ichar(s) == 10) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if
end program gap_new_line_intrinsic
