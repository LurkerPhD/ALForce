! gap_char_func_result_name_in_body_variant — 判别变体：结果名==函数名（无 RESULT 子句）
!
! 与 `gap_char_func_result_name_in_body` 同形，但去掉 `result(res)` 子句，
! 于是结果变量就是函数名本身(`quad` / `pair`)，`ctx.result_name` 为空。
!
! 判别轴: 结果名到 C++ 标识符的映射只能有一条权威(`_ret_var_name`)，它同时
!   回答两种情况——
!     * `RESULT(res)`：`ctx.result_name` 命中 ⇒ `_ret_<unit>_`
!     * 无 RESULT 子句：结果名 == `ctx.unit_name` ⇒ `_ret_<name>_`
!   任何在调用点**另写一份**映射(例如只判 `lhs_name == ctx.result_name`)
!   的代理修法，在本变体上必然失效(该分支恒不命中)，生成的 C++ 仍写裸名
!   而编不过。本变体因此专杀"照抄一份改名规则"的补丁。
!
! 附加覆盖(第二个函数 `pair`): 结果名在同一函数体内既作**写出目标**(隐式
!   结果缓冲区实参)，又作**读取实参**——两条路径必须给出同一个 C++ 名字。
!
! Fortran:  PASS (gfortran 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— 裸名未声明) 在仅按 RESULT 子句改名的修法下

module gap_char_func_result_name_in_body_variant_mod
  implicit none
contains

  pure function join2(a, b)
    character(len=*), intent(in) :: a
    character(len=*), intent(in) :: b
    character(len=(len(a)+len(b))) :: join2
    join2 = a//b
  end function join2

  ! 无 RESULT 子句：结果变量即函数名 `quad`
  pure function quad(s)
    character(len=*), intent(in) :: s
    character(len=(4*len(s))) :: quad
    ! 最外层调用的写出目标正是本函数的结果
    quad = join2(join2(s, s), join2(s, s))
  end function quad

  ! 结果名既作写出目标，又作读取实参
  pure function pair(s)
    character(len=*), intent(in) :: s
    character(len=(2*len(s))) :: pair
    pair = join2(s, s)
    pair = join2(pair, '')
  end function pair

end module gap_char_func_result_name_in_body_variant_mod

program gap_char_func_result_name_in_body_variant
  use gap_char_func_result_name_in_body_variant_mod
  implicit none

  if (trim(quad('ab')) /= 'abababab') then
    write(*,'(A,A)') 'gap_char_func_result_name_in_body_variant: FAIL quad=', &
                     trim(quad('ab'))
    call exit(1)
  end if
  if (trim(pair('ab')) /= 'abab') then
    write(*,'(A,A)') 'gap_char_func_result_name_in_body_variant: FAIL pair=', &
                     trim(pair('ab'))
    call exit(1)
  end if
  write(*,'(A)') 'gap_char_func_result_name_in_body_variant: PASS'
end program gap_char_func_result_name_in_body_variant
