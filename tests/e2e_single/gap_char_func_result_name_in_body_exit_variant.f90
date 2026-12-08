! gap_char_func_result_name_in_body_exit_variant — 判别变体：
!   CHARACTER 函数结果名（含 RESULT 子句与无 RESULT 子句）作写出目标与读取实参，
!   且在失败分支与正常退出路径上同时执行带参数/关键字参数的 CALL EXIT(...)。
!
! 用途：
!   1. 验证 RESULT(res) 与无 RESULT 子句的 CHARACTER 函数体中嵌套调用能正确绑定
!      `_ret_<unit>_`，且同一结果名既作写出目标又作后续读取实参时一致；
!   2. 验证 1 参及关键字参数 `call exit(1)` / `call exit(status=2)` /
!      `call exit(status=0)` 在全部 4 种配置 (i4/i8 × gfortran/ifort) 下都能
!      通过 BUILTIN_ARG_STRATEGY["exit"] = "passthrough_zero" 正常转译并执行。

module gap_char_func_result_name_in_body_exit_variant_mod
  implicit none
contains

  pure function wrap_res(a, b) result(res)
    character(len=*), intent(in) :: a
    character(len=*), intent(in) :: b
    character(len=(len(a)+len(b))) :: res
    res = a//b
  end function wrap_res

  pure function build4_res(s) result(res)
    character(len=*), intent(in) :: s
    character(len=(4*len(s))) :: res
    res = wrap_res(wrap_res(s, s), wrap_res(s, s))
  end function build4_res

  pure function build4_nores(s)
    character(len=*), intent(in) :: s
    character(len=(4*len(s))) :: build4_nores
    build4_nores = wrap_res(s, s)
    build4_nores = wrap_res(build4_nores, '')
  end function build4_nores

  pure function echo_nores(s)
    character(len=*), intent(in) :: s
    character(len=(4*len(s))) :: echo_nores
    echo_nores = build4_nores(s)
  end function echo_nores

end module gap_char_func_result_name_in_body_exit_variant_mod

program gap_char_func_result_name_in_body_exit_variant
  use gap_char_func_result_name_in_body_exit_variant_mod
  implicit none

  if (trim(build4_res('xy')) /= 'xyxyxyxy') then
    write(*,'(A)') 'gap_char_func_result_name_in_body_exit_variant: FAIL res'
    call exit(1)
  end if
  if (trim(echo_nores('xy')) /= 'xyxy') then
    write(*,'(A)') 'gap_char_func_result_name_in_body_exit_variant: FAIL nores'
    call exit(status=2)
  end if
  write(*,'(A)') 'gap_char_func_result_name_in_body_exit_variant: PASS'
  call exit(status=0)
end program gap_char_func_result_name_in_body_exit_variant
