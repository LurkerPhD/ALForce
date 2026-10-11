! gap_char_nested_concat_result_buffer.F90
!
! 溯源: benchmark/016-json-fortran/json-fortran/src/{json_kinds,json_string_utilities,
!   json_value_module}.F90 — `USE json_kinds` sets CK = selected_char_kind('ISO_10646')
!   and CDK = selected_char_kind('DEFAULT'), then json_string_utilities defines a
!   mixed-kind `//` operator over `ucs4_join_default(ucs4_str,def_str)`, whose
!   result length is `len(ucs4_str)+len(def_str)` (an assumed-length dummy).
!   json_value_module builds error messages by concatenating three operands,
!   e.g. `'Unexpected character: "'//c//'"'` (json_value_module.F90:11479).
!
! 失败模式: BUILD_FAIL (整批全 C++ 的 sweep, build_jsonfortran) — 全库最大错误类:
!   json_value_module.cpp: `error: '_f2c_retbuf_ucs4_join_default' was not declared
!   in this scope` (355 处, 另加 _0.._20 变体)
!
! 根因(定位到的最小形态, 不修): 当 `a//b//c` 的内层 `//` 由**自定义的混合种类
! 算子**实现时, 它被降级为一次**函数调用**, 该调用的结果长度取自假定长度哑元
! (运行期才知道)。这个调用本身能得到一个正确的临时缓冲
! (`_f2c_retbuf_ucs4_join_default_0`, 声明为 `f2c::retbuf(...)`), 但当它作为
! **外层的实参**再次被同一个结果长度未知的调用包装时, 生成器走历史兜底分支,
! 发出一个**从未声明的** `_f2c_retbuf_ucs4_join_default`(无 `_0` 后缀), 且长度
! 实参直接写 0。上一层明明刚为同一调用算出过缓冲区, 这一层却不再分配。
!
! 判别轴(与已有案例的区别): gap_char_ret_len_from_assumed_length_actual[_2/_3/_4]
! 覆盖的是"结果长度取自定义了 `character(len=len(s))` 结果说明符的**自定义函数**"。
! 这里算子体是**内建混合种类拼接**的 module procedure, 调用点在同一语句里出现
! **两层同类调用**(内层是外层的实参), 且长度是 `1 + f2c::len(...)` 而非单个哑元。
! 只按"单次调用 + 单个哑元"或"只补声明"的代理修复无法覆盖此嵌套形态。
!
! Fortran:   通过 (gfortran i4/i8 编译并运行, 自检 len=3, exit 0)
! alforce:   失败 (BUILD_FAIL: '_f2c_retbuf_ucs4_join_default' 未声明)

module gap_nested_concat_mod
  implicit none
  integer, parameter :: cdk = selected_char_kind('DEFAULT')
  integer, parameter :: ck  = selected_char_kind('ISO_10646')

  ! 混合种类拼接: ck // cdk 与 cdk // ck 都归约到 ck 结果。
  interface operator(//)
    module procedure ucs4_join_default, default_join_ucs4
  end interface

contains

  pure function ucs4_join_default(ucs4_str, def_str) result(res)
    character(kind=ck, len=*), intent(in) :: ucs4_str
    character(kind=cdk,len=*), intent(in) :: def_str
    character(kind=ck,len=(len(ucs4_str)+len(def_str))) :: res
    res = ucs4_str
  end function ucs4_join_default

  pure function default_join_ucs4(def_str, ucs4_str) result(res)
    character(kind=cdk,len=*), intent(in) :: def_str
    character(kind=ck, len=*), intent(in) :: ucs4_str
    character(kind=ck,len=(len(def_str)+len(ucs4_str))) :: res
    res = ucs4_str
  end function default_join_ucs4

  subroutine take(t)
    character(kind=ck,len=*), intent(in) :: t
    if (len(t) == 3) then
      write(*,'(A,A,A,I0,A)') 'gap_char_nested_concat_result_buffer: PASS [', &
        t, '] len=', len(t), ' (expected 3)'
    else
      write(*,'(A,I0,A)') 'gap_char_nested_concat_result_buffer: FAIL len=', &
        len(t), ' (expected 3)'
      call exit(1)
    end if
  end subroutine take

  ! 同一语句里: 内层 `c // '"'` 的结果作为外层 `'A' // ...` 的实参。
  subroutine run(c)
    character(kind=ck,len=*), intent(in) :: c
    call take('A' // c // '"')
  end subroutine run

end module gap_nested_concat_mod

program gap_char_nested_concat_result_buffer
  use gap_nested_concat_mod
  implicit none
  character(kind=ck,len=1) :: c
  c = 'q'
  call run(c)
end program gap_char_nested_concat_result_buffer
