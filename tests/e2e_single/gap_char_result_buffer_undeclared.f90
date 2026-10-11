! gap_char_result_buffer_undeclared — CHARACTER 函数返回值的隐藏缓冲区引用了未声明名字
!
! 失败模式(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran):
!   作为**语句级临时量**物化的 CHARACTER*(*) 函数调用, 其隐藏结果缓冲区
!   参数写成了不带序号的 `_f2c_retbuf_<fn>`, 而整个翻译单元里只声明了带序号的
!   `_f2c_retbuf_<fn>_0` / `_1` / ...:
!
!     auto _f2c_wtmp_0 = F2C_ABI_MODULE(gap_retbuf_mod, join2)(
!         _f2c_retbuf_join2, 0, ...);          // ← 从未声明, 也从不带序号
!
!     error: '_f2c_retbuf_join2' was not declared in this scope;
!            did you mean '_f2c_retbuf_join2_0'?
!
!   同一形态在语料里出现在**两侧**:
!     * 调用点 —— `jf_test_01.cpp` 的 `write(*,'(A)') ...//join(...)`
!       (`_f2c_wtmp_N`), 以及 `json_value_module.cpp` 里把该调用放进
!       WRITE 语句 / 嵌套表达式的各处;
!     * 定义侧 —— `json_string_utilities.cpp` 里 `ucs4_join_default`
!       自身的结果缓冲区拼接(第 91/255/420 行), 即函数**体**里对该函数的
!       递归式引用。
!   合计 28 + 14 + 13 + 9 + 6 + ... ≈ 65 条, 是仅次于指针组件一族的第二大族。
!
! 根因(语义权威): 隐藏结果缓冲区的宽度最终由
!   `_char_ret_result_len_arg`(src/lowering/expr_hir.py) 从
!   `ctx.char_return_len_specs`(CharLenPass 发布的**被调方**结果长度说明符)
!   对该次调用的实参做改写得到。当改写失败时, `_lower_char_ret_call` 走
!   "历史 fallback" 分支, 直接发 `CppVariableRef(name=f"_f2c_retbuf_{name}")`
!   —— 一个**从不声明**的名字(该分支自己的注释也承认这会让编译失败)。
!   而同一函数在别处能改写成功时, 物化的是 `_f2c_retbuf_{name}_{n}`
!   (`_char_ret_temp_name`, 带每单元计数器)。于是同一单元里两种拼法并存,
!   未声明的那种必然编不过。
!
! 判别轴: 长度改写必须**失败**, 同时该调用又必须落在"作为语句级临时量物化"
!   的路径上(`write(*,'(A)') <调用>` 与 `out = <调用>` 都会物化)。本 fixture
!   用 `a = 'value = '`(固定长度) + `b = trim(cval)`(整值变量, 其语义类型是
!   定长 character(len=20))使 `LEN(b)` 的叶子在改写时拿不到宽度 —— 语料里
!   对应的正是 `f2c::trim(cval)` / `f2c::trim(f2c::adjustl(str))` 这类
!   **整值函数实参**。对照: 把实参换成函数**调用**(`tag()`)或字面量时,
!   同一份源码改写成功, 生成的是正确的 `_f2c_retbuf_join2_0`。
!
! 溯源: benchmark/016-json-fortran/json-fortran/src/json_string_utilities.F90
!   的 `ucs4_join_default`(`character(len=(len(ucs4_str)+len(def_str)))`),
!   调用点 `jf_test_01.F90:60` `write(error_unit,'(A)') 'JSON-Fortran
!   version: '//json_fortran_version()`。
!
! Fortran:  PASS (gfortran i4/i8 编译并运行, 打印自检结果, exit 0)
! alforce:  FAIL (BUILD_FAIL —— 唯一一条 error:
!            '_f2c_retbuf_join2' was not declared in this scope)

module gap_retbuf_mod
  implicit none

contains

  ! 结果长度说明符 `len(a)+len(b)`: 隐藏结果缓冲区的宽度必须由调用点按
  ! **本次调用的实参**改写出来。
  pure function join2(a, b) result(res)
    character(len=*), intent(in) :: a
    character(len=*), intent(in) :: b
    character(len=(len(a)+len(b))) :: res
    res = a//b
  end function join2

end module gap_retbuf_mod

program gap_char_result_buffer_undeclared
  use gap_retbuf_mod
  implicit none
  character(len=20) :: cval
  cval = 'hello'

  ! 实参之一是**整值函数** `trim(cval)`: 宽度改写拿不到它的宽度,
  ! 于是隐藏缓冲区退化成未声明的 `_f2c_retbuf_join2`。
  write(*,'(A)') join2('value = ', trim(cval))

  if (trim(join2('value = ', trim(cval))) == 'value = hello') then
    write(*,'(A)') 'gap_char_result_buffer_undeclared: PASS'
  else
    write(*,'(A)') 'gap_char_result_buffer_undeclared: FAIL'
    call exit(1)
  end if
end program gap_char_result_buffer_undeclared
