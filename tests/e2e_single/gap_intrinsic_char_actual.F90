! gap_intrinsic_char_actual.F90 — 来源: benchmark/016-json-fortran
!   json-fortran/test/jf_test_04.F90  (core%add(inp,'x'//trim(istr),i))
!   json-fortran/test/jf_test_08/12/15/19/24/33/34/39/46/53.F90
!
! 生产周期: test/jf_test_04.F90  失败: F2C_FAIL -> H008
!   error[H008]: unit 'TEST_4' contains an untyped expression (HirMemberAccess):
!                ExprTypeResolutionPass left cpp_type=None
!
! 根因: 泛型 type-bound 引用按【实参的类型】派发具体过程 (F2018 15.5.2.4),
!       而 ExprTypeResolutionPass 只给【有返回值的】内建调用填 cpp_type:
!       `_call_type` 先豁免全部内建 (is_intrinsic -> None), 再只为
!       MAX/MIN (reduction) 与 INT/REAL/DBLE (conversion) 这两类破例。
!       结果: 一个【返回值就被丢弃】的内建, 只作为实参转发时(实测 TRIM 与
!       ADJUSTL), 它的 cpp_type 仍是 None。派发拿这个 None 去比对 dummy 的
!       类型 —— `_ident(None)` 恒为 None, 而 `_params_match` 的口径是
!       "None 不能证明相等", 于是一旦某个具体过程的区分参数就落在这个实参
!       上, 该具体过程被跳过, 整个泛型匹配不到候选: 引用留在 cpp_type=None
!       -> H008。
!
!   016 的形状 (jf_test_04.F90:78):
!       character(kind=json_CK,len=10) :: istr
!       call core%add(inp, 'x'//trim(istr), i)
!
!       generic,public :: add => json_value_add_member, ...,
!                                json_value_add_string, &      ! dummies: CHARACTER
!                                ...                            ! 太多具体, 无法靠 arity 兜住
!       实参类型 (实测 DEBUG 插桩):
!           inp  -> json_value            (有类型)
!           name -> CppStringType '//' 链
!           val  -> trim(istr)            -> cpp_type=None   <== 本根因
!       json_value_add_* 的最后一个 dummy 分别是 CHARACTER / f2c_i1 / f2c_r4 /
!       f2c_r8 / f2c_l4 —— 区分它们的正是【值那个实参的类型】。TRIM 的 None
!       使 CHARACTER 那一支的 `VAL:CHARACTER vs None` 不成立, 而其余各支的
!       VAL 与 None 同样不成立, 于是一个候选都命中不了 -> `via.cpp_type=None`。
!
!   本 stem 上还有【另一条独立根因】(条件编译分支里重复声明的 KIND 参数被折错
!   —— 即 `json_kinds` 的 IK), 实测它是必要非充分: 只修那条, TEST_4 的 H008 从
!   6 条降到 2 条, 剩下的 2 条正好是本案例复现的两个内建实参调用点 (jf_test_04
!   的第 78 行 `add` 与第 95 行 `print`)。因此本案例是那条修完之后 TEST_4 仍然
!   失败的残余成因, 缺它那 2 条不会消失。
!
! 边界 (两个判别对照, 缺任一案例就不指向本根因):
!   1. 去掉那个 `trim(...)` 实参(传无内建的字符串) -> 转换成功 (实测
!      Generated 1 file(s), 0 error(s));
!   2. 把 `trim(buf)` 换成 `real(k)` (【类型转换】内建, KIND 决定结果类型,
!      `_conversion_intrinsic_type` 已经破例) -> 也转换成功。
!   ⇒ 失败当且仅当"泛型派发的区分实参是一个非转换内建的调用"。
!
! 语义权威: 内建函数的【结果类型】由 Fortran 标准固定, 与运行期无关
!   (F2018 16.9: TRIM 的结果是"与实参同 kind、同类型参数"的字符;
!   ADJUSTL 同)。派发要用的是这个结果类型, 而不是"运行期才知道"。
!
! Fortran:   通过 (编译并运行，输出 int=7 / text len=5 [hello] / text len=5 [hello] /
!                   text len=5 [world])
! alforce:   失败 (error[H008] x2: unit 'gap_intrinsic_char_actual' contains an
!                   untyped expression (HirMemberAccess):
!                   ExprTypeResolutionPass left cpp_type=None —— 两个内建实参
!                   的调用点各报一条)

module gap_char_actual_mod
  implicit none
  type :: emit_t
  contains
    procedure :: emit_int
    procedure :: emit_text
    generic, public :: emit => emit_int, emit_text
  end type emit_t
contains
  subroutine emit_int(self, n)
    class(emit_t), intent(in) :: self
    integer, intent(in) :: n
    print '(A,I0)', 'int=', n
  end subroutine emit_int

  subroutine emit_text(self, s)
    class(emit_t), intent(in) :: self
    character(len=*), intent(in) :: s
    print '(A,I0,A,A,A)', 'text len=', len_trim(s), ' [', trim(s), ']'
  end subroutine emit_text
end module gap_char_actual_mod

program gap_intrinsic_char_actual
  use gap_char_actual_mod
  implicit none
  type(emit_t) :: o
  character(len=20) :: buf
  buf = 'hello   '
  call o%emit(7)              ! integer actual -> emit_int, 7
  call o%emit(trim(buf))      ! TRIM's result is CHARACTER -> emit_text, hello
  call o%emit(adjustl(buf))   ! ADJUSTL's result is CHARACTER -> emit_text, hello
  call o%emit('world')        ! literal -> emit_text, world
end program gap_intrinsic_char_actual
