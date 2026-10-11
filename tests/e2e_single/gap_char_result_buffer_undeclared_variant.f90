! gap_char_result_buffer_undeclared_variant — 判别变体 (强化测试, 不修改任何既有案例)
!
! 同族的第二、第三种形态, 用来否证 (a) "只在缺缓冲处补声明" 与 (b) "按 TRIM
! 名字特判" 两类代理修法:
!
!   1. 实参换成**另一个** CHARACTER 内建 **ADJUSTL** —— 与 TRIM 同族
!      (intrinsics.CHARACTER_RESULT_INTRINSICS 的 None 条目: 结果长度是
!      对实参的表达式 LEN(STRING)), 但拼写与运行时 helper 都不同
!      (f2c::adjustl, 返回 fstring<N> 而非 std::string)。只把 TRIM 写进白名单
!      的修法在这里必然退回 `_f2c_retbuf_glue` (未声明) 而编不过。
!
!   2. 实参换成**嵌套**内建 `ADJUSTL(TRIM(cval))` —— 结果宽度需要穿过两层
!      内建求值 (std::string 的 .size() 作为外层 f2c::len 的输入)。只解析
!      单层内建的修法在这里失败。
!
! 两处都同时校验**数值正确** (不只是能编过): 缓冲区宽度若退化成 0 (cpp_type
! 的 length-0 "非静态已知" 答案), 编译能过但结果被截断, 断言会打印 FAIL。
!
! Fortran:  PASS (gfortran/ifort 编译并运行, 打印自检结果, exit 0)

module gap_retbuf_var_mod
  implicit none

contains

  ! 结果长度说明符 `len(a)+len(b)`: 隐藏结果缓冲区的宽度必须由调用点按
  ! **本次调用的实参**改写出来 (与主案例同一权威)。
  pure function glue(a, b) result(res)
    character(len=*), intent(in) :: a
    character(len=*), intent(in) :: b
    character(len=(len(a)+len(b))) :: res
    res = a//b
  end function glue

end module gap_retbuf_var_mod

program gap_char_result_buffer_undeclared_variant
  use gap_retbuf_var_mod
  implicit none
  character(len=20) :: cval
  cval = 'hello'

  ! (1) 另一内建成语 ADJUSTL (非 TRIM): 宽度 2 + LEN(ADJUSTL(cval))。
  write(*,'(A)') glue('x=', adjustl(cval))

  ! (2) 嵌套内建 ADJUSTL(TRIM(cval)): 宽度 2 + LEN(ADJUSTL(TRIM(cval))),
  !     cval 无尾随空格, 故 trim 后仍为 5 个字符。
  write(*,'(A)') glue('y=', adjustl(trim(cval)))

  if (glue('x=', adjustl(cval)) == 'x=hello' .and. &
      glue('y=', adjustl(trim(cval))) == 'y=hello') then
    write(*,'(A)') 'gap_char_result_buffer_undeclared_variant: PASS'
  else
    write(*,'(A)') 'gap_char_result_buffer_undeclared_variant: FAIL'
    call exit(1)
  end if
end program gap_char_result_buffer_undeclared_variant
