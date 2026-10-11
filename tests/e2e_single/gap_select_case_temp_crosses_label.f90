! gap_select_case_temp_crosses_label — CASE 体内的语句级临时量跨越了后面的 case 标签
!
! 失败模式(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran):
!   SELECT CASE 落成 C++ `switch` 时, 某个 CASE 体里**在语句中途**物化的
!   局部临时量(这里是被调用函数的隐藏结果缓冲区, 也可是 `_do_it_*` /
!   `_f2c_cat_*` 一类)被直接声明在 case 标签之后、下一个 case 标签之前,
!   而 C++ 的 case 标签**不引入作用域** —— 跳过后面的 case 标签即"跨过"了
!   该初始化:
!
!     switch (k) {
!         case 1:
!             f2c::fstring_dyn _f2c_retbuf_join2_0 = f2c::retbuf(1 + 1);
!             ...
!             break;
!         case 2:                       // ← error: jump to case label
!             ...
!     }
!
!     error: jump to case label
!     note:   crosses initialization of 'f2c::fstring_dyn _f2c_retbuf_join2_0'
!
!   语料里 17 条: `json_string_utilities.cpp` 的 `case backslash:` /
!   `case "\"":` / `case slash:`(unescape_string 的 SELECT CASE 体里正是
!   对该函数的调用), 以及 `json_value_module.cpp` 的同类位置。
!
! 根因(语义权威): 语句的"前置临时量"(statement prelude)由
!   `_char_ret_prelude`(src/lowering/expr_hir.py)产出, 并被**就地**拼进
!   产生它的那条语句之前; 当那条语句是 SELECT CASE 的一个 CASE 体时,
!   prelude 就落在 case 标签与下一个 case 标签之间。Fortran 的 CASE 体
!   不是独立作用域(F2018 11.1.3), 所以翻译器必须自己给 C++ 那一侧补上
!   作用域 —— 让 CASE 体的声明不跨标签。
!
! 判别轴: CASE 体内必须**在语句中途**产生一个带初始化的声明(语句级临时量),
!   且它后面还有别的 case 标签。本 fixture 用整数选择器(保证生成的 switch
!   本身合法), 使这条 error 成为**唯一**症状: 若把 `case (2)` / `case default`
!   删掉, 同一份源码就不再有跨标签的跳转。
!
! 独立性: 本条与 `gap_char_result_buffer_undeclared` 是**两个**缺陷 ——
!   即使把缓冲区名字改对(生成 `_f2c_retbuf_join2_0`, 本案例生成的正是这个
!   名字), 声明仍然落在 case 标签之间, 本条 error 依旧存在。
!
! 溯源: benchmark/016-json-fortran/json-fortran/src/json_string_utilities.F90
!   `unescape_string` 的 `select case(c)`(第 671 行起), CASE 体内
!   `str_tmp(m:m+1) = ucs4_join_default(backslash, c)`。
!
! Fortran:  PASS (gfortran i4/i8 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— `jump to case label` × 2, 无其它杂音)

module gap_selcase_mod
  implicit none

contains

  pure function join2(a, b) result(res)
    character(len=*), intent(in) :: a
    character(len=*), intent(in) :: b
    character(len=(len(a)+len(b))) :: res
    res = a//b
  end function join2

end module gap_selcase_mod

program gap_select_case_temp_crosses_label
  use gap_selcase_mod
  implicit none
  integer :: k
  character(len=16) :: s
  integer :: hits

  hits = 0
  do k = 1, 3
    s = ' '
    select case (k)
    case (1)
       ! 语句级临时量: 隐藏结果缓冲区声明在 case 1 体内, 而 case 2 的
       ! 标签要跳过它 —— C++ 的 case 标签不引入作用域。
       write(s,'(A)') join2('a', 'b')
    case (2)
       write(s,'(A)') 'two'
    case default
       write(s,'(A)') 'other'
    end select
    if (trim(s) == 'ab' .or. trim(s) == 'two' .or. trim(s) == 'other') hits = hits + 1
  end do

  if (hits == 3) then
    write(*,'(A)') 'gap_select_case_temp_crosses_label: PASS'
  else
    write(*,'(A,I0)') 'gap_select_case_temp_crosses_label: FAIL hits=', hits
    call exit(1)
  end if
end program gap_select_case_temp_crosses_label
