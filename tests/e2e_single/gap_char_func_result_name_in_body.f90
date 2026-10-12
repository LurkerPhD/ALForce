! gap_char_func_result_name_in_body — CHARACTER 函数的结果名在函数体里被当成裸名引用
!
! 失败模式(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran round 4):
!   CHARACTER 函数把结果作为**另一个 CHARACTER 函数的实参/写出目标**使用时，
!   调用点把结果变量写成了 Fortran 的**结果名**本身，而函数头部声明的是
!   ABI 改写后的 `_ret_<name>_`，于是引用悬空：
!
!     void F2C_ABI_MODULE(c3_mod, quad)(void* _p__ret_quad_, ...) {
!         f2c::fstring_view _ret_quad_(static_cast<char*>(_p__ret_quad_), ...);
!         ...
!         F2C_ABI_MODULE(c3_mod, join2)(res.data(), res.capacity(), ...);
!                                        ^^^ 从未声明
!     error: 'res' was not declared in this scope
!
!   语料里 `json_string_utilities.F90` 的 `ucs4_join_default` /
!   `default_join_ucs4` 各一条(`res`)，即 `res = ucs4_str//to_unicode(def_str)`
!   这一句：右值里对 `to_unicode` 的调用需要把本函数的 CHARACTER 结果缓冲区
!   当实参传下去，而它被拼成了裸 `res`。
!
! 根因(语义权威): CHARACTER 函数结果在 C++ 里没有自己的名字，只有声明侧的
!   `_ret_<name>_`(见 `_lower_char_ret_call` / 函数头 ABI 改写)。结果名 →
!   ABI 名字的**唯一映射**发生在函数头部那段声明；函数体里把"本单元的结果
!   变量"作为实参传出的那条路径没有走这个映射，直接发了 Fortran 结果名。
!   即：同一份语义(结果变量的名字)有两个拼法，只有一处是权威。
!
! 判别轴: 结果名必须作为**调用实参**(写出目标)出现在**函数体内**，且该调用
!   是 CHARACTER 结果函数。对照：
!     * 同一函数体里 `res = a//b`(纯赋值) → PASS，结果名被正确写成 `_ret_.._`；
!     * 结果只作为**函数返回值**被调用方使用(调用方物化 `_f2c_retbuf_*`) → PASS。
!   本 fixture 用两层 `join2(join2(s,s), join2(s,s))` 压到最小：内层两次调用
!   是普通实参(正确物化 `_f2c_retbuf_join2_N`)，最外层调用的**写出目标**
!   正是本函数的结果 `res` ⇒ 只有最后那条 `res.data()` 悬空。
!
! 溯源: benchmark/016-json-fortran/json-fortran/src/json_string_utilities.F90
!   `ucs4_join_default`(第 852-862 行, `res = ucs4_str//to_unicode(def_str)`)
!   与 `default_join_ucs4`(第 870-880 行)。
!
! Fortran:  PASS (gfortran 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— 'res' was not declared in this scope)

module gap_char_func_result_name_in_body_mod
  implicit none
contains

  pure function join2(a, b) result(res)
    character(len=*), intent(in) :: a
    character(len=*), intent(in) :: b
    character(len=(len(a)+len(b))) :: res
    res = a//b
  end function join2

  ! 函数体里把**本函数的结果** res 作为 join2 的写出目标
  pure function quad(s) result(res)
    character(len=*), intent(in) :: s
    character(len=(4*len(s))) :: res
    res = join2(join2(s, s), join2(s, s))
  end function quad

end module gap_char_func_result_name_in_body_mod

program gap_char_func_result_name_in_body
  use gap_char_func_result_name_in_body_mod
  implicit none

  if (trim(quad('ab')) == 'abababab') then
    write(*,'(A)') 'gap_char_func_result_name_in_body: PASS'
  else
    write(*,'(A)') 'gap_char_func_result_name_in_body: FAIL'
    call exit(1)
  end if
end program gap_char_func_result_name_in_body
