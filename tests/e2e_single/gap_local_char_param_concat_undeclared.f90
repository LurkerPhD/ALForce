! gap_local_char_param_concat_undeclared — 局部 CHARACTER PARAMETER（拼接初始化）不产声明
!
! 失败模式(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran round 4):
!   子程序内 `character(len=*), parameter :: s = a//b` 的**拼接**初始化式
!   折叠不出常量，于是该 PARAMETER 既不物化也不声明，而使用点仍按名字引用，
!   生成的 C++ 编不过：
!
!     if (f2c::scan(str, specials) > 0) {      // ← specials 从未声明
!     error: 'specials' was not declared in this scope
!
!   语料里这一类共 8 + 8 条(`slash` / `backslash` / `specials` /
!   `specials_no_slash` / `newline` / `bspace` / ...)，全部在
!   `json_string_utilities.F90::escape_string` / `unescape_string` 的
!   **局部**参数表里：
!     character(kind=CK,len=*),parameter :: specials_no_slash = quotation_mark//&
!                       backslash//bspace//formfeed//newline//carriage_return//horizontal_tab
!     character(kind=CK,len=*),parameter :: specials = specials_no_slash//slash
!
! 根因(语义权威): 局部 PARAMETER 的声明由 `_build_unit_param_decls`
!   (src/passes/lower_to_cppir.py) 发布，而它只遍历 `ctx.param_globals`
!   中**折叠成功**的条目。`ParamCollectPass._collect_param_symbol` 在
!   `init_str` 为空时根本不 append 条目(只写 `_unit_param_values`，而那张表
!   只供 BLOCK DATA 按单元折叠用)，声明侧因此对这个名字一无所知；使用侧
!   (`_should_skip_implicit_decl`) 又因为符号是 PARAMETER 而跳过隐式声明。
!   两处合起来 = 名字有引用、无声明。
!   折叠失败发生在 `src/param_expr.py`：`_resolve_binary` 只折叠数值二元运算
!   (`_binary_value`)，字符 `//` 返回 None；`resolve_hir_param_expr` 收到 None
!   就放弃整个常量。
!
! 判别轴: 初始化式必须是**拼接**(字符二元运算)，而不是字面量或 `achar` 单值
!   ——后者(`character(len=*),parameter :: p = 'x'` / `= achar(47)`)都能正常
!   物化成 `static f2c::fstring<...>`。本 fixture 取语料的局部拼接形态，
!   并把 `specials` 嵌套引用 `specials_no_slash` 这一层也带上(语料正是两层)。
!
! 溯源: benchmark/016-json-fortran/json-fortran/src/json_string_utilities.F90
!   `escape_string`(第 511-518 行)的 `specials_no_slash` / `specials`。
! 生产兄弟(同形态、同轮 baseline 里同样报 "was not declared"):
!   `test/jf_test_08.F90` 的 `str` / `str2` / `str_invalid`(拼接里含具名局部
!   `newline`)；纯字面量拼接那一支见变体
!   `gap_local_char_param_concat_undeclared_2`(`jf_test_53/52/42`)。
!
! Fortran:  PASS (gfortran 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— 'specials' was not declared in this scope)

module gap_local_char_param_concat_mod
  implicit none
contains

  subroutine has_special(str, hit)
    character(len=*), intent(in) :: str
    integer, intent(out) :: hit
    ! 局部 CHARACTER PARAMETER：初始化式是拼接，折叠不出常量
    character(len=*), parameter :: specials_no_slash = '"'//achar(92)//achar(8)
    character(len=*), parameter :: specials = specials_no_slash//achar(47)
    hit = 0
    if (scan(str, specials) > 0) hit = 1
  end subroutine has_special

end module gap_local_char_param_concat_mod

program gap_local_char_param_concat_undeclared
  use gap_local_char_param_concat_mod
  implicit none
  integer :: hit

  call has_special('a/b', hit)
  if (hit == 1) then
    write(*,'(A)') 'gap_local_char_param_concat_undeclared: PASS'
  else
    write(*,'(A,I0)') 'gap_local_char_param_concat_undeclared: FAIL hit=', hit
    call exit(1)
  end if
end program gap_local_char_param_concat_undeclared
