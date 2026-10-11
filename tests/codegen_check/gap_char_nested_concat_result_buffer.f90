! CODEGEN_CHECK
! gap_char_nested_concat_result_buffer.f90 — 从 e2e_single 迁来的 codegen_check
!
! 为什么是 codegen_check 而不是 e2e: 本 fixture 的 **Fortran 参考**在 ifort 上
! **永远编不过** —— 它需要 character(kind=4) (UCS-4), 而 ifort 没有 UCS-4 字符
! 种类: selected_char_kind('ISO_10646') 返回 -1, character(kind=4) 直接报
! error #6684。所以 ifort i4/i8 是永久 FORTRAN_BUILD_FAIL; e2e 类会给每个配置都
! 建参考可执行文件, 于是本测试永远闭合不了。codegen_check **只转换、不建参考、
! 不运行、不比 stdout**, 判定改由生成 C++ 上的 CHECK 断言承担 —— 四种配置一视同仁。
! (可移植的兄弟 gap_char_nested_concat_result_buffer_variant.F90 不含 KIND 选
!  择子, 故留在 e2e; 而 KIND 折叠这条覆盖只有本 fixture 有。)
!
! 溯源: benchmark/016-json-fortran/json-fortran/src/{json_kinds,json_string_utilities,
!   json_value_module}.F90 — `USE json_kinds` sets CK = selected_char_kind('ISO_10646')
!   and CDK = selected_char_kind('DEFAULT'), then json_string_utilities defines a
!   mixed-kind `//` operator over `ucs4_join_default(ucs4_str,def_str)`, whose
!   result length is `len(ucs4_str)+len(def_str)` (an assumed-length dummy).
!   json_value_module builds error messages by concatenating three operands,
!   e.g. `'Unexpected character: "'//c//'"'` (json_value_module.F90:11479).
!
! 失败模式(修复前): BUILD_FAIL (整批全 C++ 的 sweep, build_jsonfortran) — 全库最大
!   错误类: json_value_module.cpp: `error: '_f2c_retbuf_ucs4_join_default' was not
!   declared in this scope` (355 处, 另加 _0.._20 变体)
!
! 根因(修复前的最小形态): 当 `a//b//c` 的内层 `//` 由**自定义的混合种类算子**
!   实现时, 它被降级为一次**函数调用**, 结果长度取自假定长度哑元(运行期才知道)。
!   这个调用本身能得到一个正确的临时缓冲(`_f2c_retbuf_ucs4_join_default_1`, 声明
!   为 `f2c::retbuf(...)`), 但当它作为**外层的实参**再次被同一个结果长度未知的调用
!   包装时, 生成器走历史兜底分支, 发出一个**从未声明的** `_f2c_retbuf_ucs4_join_default`
!   (无 `_N` 后缀), 且长度实参直接写 0 —— 用的正是裸名字做调用实参。
!
! 判别轴(与兄弟案例的区别): gap_char_ret_len_from_assumed_length_actual[_2/_3/_4]
!   覆盖的是"结果长度取自定义了 `character(len=len(s))` 结果说明符的**自定义函数**"。
!   这里算子体是**内建混合种类拼接**的 module procedure, 调用点在同一语句里出现
!   **两层同类调用**(内层是外层的实参), 且长度是 `1 + f2c::len(...)` 而非单个哑元。
!
! 断言面(生成文本, 四配置同形, 只有 int 宽度不同):
!   * KIND 折叠: selected_char_kind('ISO_10646') 必须折成 4 —— 旧码答 -2(不可用),
!     混合种类泛型的两个 specific 遂不可区分。`ck = 4` 与 int 宽度无关, 故不限定。
!   * 两个嵌套结果缓冲都必须**声明**: 内层 default_join_ucs4_0, 外层
!     ucs4_join_default_1 各是一个 `f2c::fstring_dyn ... = f2c::retbuf(...)`。
!   * 反向红线: 裸 `_f2c_retbuf_ucs4_join_default,`(无 `_N` 后缀, 紧跟逗号,
!     即缺陷里"未声明名字作调用实参"的形态)不得出现。之所以带逗号: 正确的
!     `_f2c_retbuf_ucs4_join_default_1` 会把 `_1` 插在名字与后续之间
!     (`.data()` / `.capacity()` / `=` / `;`), 故 `...default,` 只在缺陷里成立。
!     (缺陷形态见 tdd_audit/FINDINGS.md P6: 变体侧实测
!      `F2C_ABI_MODULE(...catjoin)(_f2c_retbuf_catjoin, 0, _f2c_retbuf_catjoin_0.data(), ...)`。)
!
! Fortran:   通过 (gfortran i4/i8 编译并运行, 自检 len=3, exit 0); ifort 无 UCS-4,
!            参考本身编不过 —— 这正是本测试改判 codegen_check 的原因。
! alforce:   通过 (四配置生成文本均满足以下断言)
! CHECK: HAS ck = 4
! CHECK: HAS _f2c_retbuf_default_join_ucs4_0
! CHECK: HAS _f2c_retbuf_ucs4_join_default_1
! CHECK: NOT _f2c_retbuf_ucs4_join_default,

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
