! gap_local_param_array_implied_do_undeclared — 局部 PARAMETER 数组（implied-do 初始化）不产声明
!
! 失败模式(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran round 4):
!   子程序内 `character(len=1), dimension(22), parameter :: valid_chars = &
!   [ (achar(i), i=48,57), ... ]` 的 implied-do 数组构造式折叠不出常量，
!   于是该 PARAMETER 数组既不物化也不声明，使用点仍是裸名字：
!
!     if (!(f2c::any(str({i, i}) == valid_chars))) {   // ← valid_chars 从未声明
!     error: 'valid_chars' was not declared in this scope
!
!   语料里 `json_string_utilities.F90::valid_json_hex` 的这一条即此形态。
!
! 根因(语义权威): 与 `gap_local_char_param_concat_undeclared` 同一处——
!   局部 PARAMETER 的声明由 `_build_unit_param_decls`
!   (src/passes/lower_to_cppir.py) 从 `ctx.param_globals` 发布，而
!   `ParamCollectPass._collect_param_symbol` 只在 `init_str` 非空时 append
!   条目。`src/param_expr.py::_resolve_array_constructor` 对**每一个元素**
!   调 `resolve_hir_param_expr`，任一元素折叠失败(implied-do 的 `achar(i)`
!   不是字面量)即整体返回 None ⇒ 声明侧看不到这个名字。
!   注意本例里 implied-do 的循环变量 `i` 本身是**已被声明的运行时变量**
!   (gfortran 也接受这种写法并按其值折叠)，所以这不是"未声明符号"问题，
!   而是常量折叠器不认识 implied-do 构造式。
!
! 判别轴: 初始化式是**带 implied-do 的数组构造式**。对照：元素全是字面量的
!   数组 PARAMETER(`character(len=1),dimension(3),parameter::v=['a','b','c']`)
!   正常物化成 `static f2c::array<f2c::fstring<1>> v = {"a","b","c"};`。
!   本 fixture 保留 22 元素的完整三段 implied-do(语料形状)，并保留 `i`
!   同时是运行时循环变量的双重身份。
!
! 溯源: benchmark/016-json-fortran/json-fortran/src/json_string_utilities.F90
!   `valid_json_hex`(第 790-793 行)的 `valid_chars`。
!
! Fortran:  PASS (gfortran 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— 'valid_chars' was not declared in this scope)

module gap_local_param_array_implied_do_mod
  implicit none
contains

  function valid_hex(str) result(valid)
    character(len=*), intent(in) :: str
    logical :: valid
    integer :: n
    integer :: i
    ! 局部 PARAMETER 数组：初始化式是 implied-do 构造式，折叠不出常量
    character(len=1), dimension(22), parameter :: valid_chars = &
        [ (achar(i), i=48,57), & ! decimal digits
          (achar(i), i=65,70), & ! capital A-F
          (achar(i), i=97,102) ] ! lowercase a-f
    valid = .false.
    n = len(str)
    if (n == 4) then
      do i = 1, n
        if (.not. any(str(i:i) == valid_chars)) return
      end do
      valid = .true.
    end if
  end function valid_hex

end module gap_local_param_array_implied_do_mod

program gap_local_param_array_implied_do_undeclared
  use gap_local_param_array_implied_do_mod
  implicit none

  if (valid_hex('1AF3') .and. .not. valid_hex('ZZZZ')) then
    write(*,'(A)') 'gap_local_param_array_implied_do_undeclared: PASS'
  else
    write(*,'(A)') 'gap_local_param_array_implied_do_undeclared: FAIL'
    call exit(1)
  end if
end program gap_local_param_array_implied_do_undeclared
