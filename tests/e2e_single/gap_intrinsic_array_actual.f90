! gap_intrinsic_array_actual.f90 — 来源: benchmark/016-json-fortran
!   json-fortran/test/jf_test_12.F90  (call json%add( meta_array, 'data', reshape( raw_array, [ size(raw_array) ] ) ))
!   json-fortran/test/jf_test_39.F90 / jf_test_46/53.F90  (同族 H008 形状)
!   json-fortran/src/json_value_module.F90  (generic,public :: add => json_value_add_member, ...)
!
! 生产周期: test/jf_test_12.F90  失败: F2C_FAIL -> H008
!   error[H008]: unit 'TEST_12' contains an untyped expression (HirMemberAccess):
!                ExprTypeResolutionPass left cpp_type=None
!   (实测复现: 只转换 src/ 的 6 个模块 + 该 test 文件, 报错点即 jf_test_12.F90:84
!    的 `json%add`, 与生成日志里的 HirMemberAccess 签名逐字一致。)
!
! 根因: 泛型 type-bound 引用按【实参的类型】派发具体过程 (F2018 15.5.2.4),
!       而 ExprTypeResolutionPass 只给【已收录进族表】的内建填 cpp_type:
!       该 pass 先豁免全部内建 (is_intrinsic -> None), 再只为三类破例 ——
!         (a) MAX/MIN (reduction),
!         (b) INT/REAL/DBLE (conversion, 由 KIND 选择子定宽),
!         (c) TRIM/ADJUSTL/ADJUSTR (CHARACTER_RESULT_INTRINSICS)。
!       其余内建的 cpp_type 仍是 None —— 包括【数组族】:
!         SIZE / COUNT / UBOUND / LBOUND / SUM / MAXVAL (array inquiry/reduction,
!         结果 INTEGER) 与 RESHAPE (array transform, 结果数组)。
!       派发拿这个 None 去比对 dummy 的类型: `_ident(None)` 恒为 None, 而
!       `_params_match` 的口径是 "None 不能证明相等", 于是落在该实参上的具体
!       过程被跳过, 整个泛型匹配不到候选 -> 引用留在 cpp_type=None -> H008,
!       该文件产不出 .cpp。
!
!   016 的形状 (jf_test_12.F90:84):
!       call json%add( meta_array, 'data', reshape( raw_array, [ size(raw_array) ] ) )
!       generic,public :: add => json_value_add_member, ..., json_value_add_array, ...
!       第 3 个实参 reshape(...) 的类型正是区分「数组具体过程」的那一位;
!       它无类型 -> 数组那支不成立 -> 一个候选都命中不了。
!
!   ⇒ 这不是某条分支漏了赋值。族表 (src/intrinsics.py) 是「内建的结果类型」
!      的唯一权威, 而数组族还没有被收录进去。判别依据是【族的身份】, 不是
!      逐个名字: 本案例同时钉住族内的两个成员 —— SIZE (inquiry, 结果 INTEGER
!      标量) 与 RESHAPE (transform, 结果数组) —— 一个只写死其中一支的代理修法
!      会在另一支上当场失败 (见 gap_intrinsic_array_actual_variant.f90)。
!
! 边界 (判别对照, 已实测):
!   把判别实参换成【普通数组变量】(`integer :: v(4); call h%put(v)`) 或
!   【INT / REAL 转换内建】-> 转换成功 (Generated 1 file(s), 0 error(s))。
!   即失败当且仅当判别实参是【尚未收录进族表的内建调用】。
!
! 语义权威: 内建的结果类型由标准按【族的身份】固定, 与运行期无关 ——
!   SIZE(ARRAY) -> INTEGER 标量 (F2018 16.9.163); RESHAPE(SOURCE, SHAPE
!   [,PAD][,ORDER]) -> 与 SOURCE 同类型同种别的数组 (F2018 16.9.163)。
!   族表 src/intrinsics.py 是这条规则的唯一落点。
!
! Fortran:   通过 (4 个配置均 exit 0, stdout 有 PASS 自检, stderr 为空)
! alforce:   失败 (error[H008]: unit 'RUN' contains an untyped expression
!                   (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None)

module gap_intrinsic_array_actual_mod
  implicit none
  private
  public :: run

  type, public :: holder
     integer :: n = 0    !! accumulator, so the run is observable
   contains
     procedure, pass(me) :: put_scalar   !! discriminator: INTEGER scalar
     procedure, pass(me) :: put_array    !! discriminator: INTEGER array
     generic, public :: put => put_scalar, put_array
  end type holder

contains

  subroutine put_scalar(me, v)
    class(holder), intent(inout) :: me
    integer, intent(in) :: v
    me%n = me%n + v
  end subroutine put_scalar

  subroutine put_array(me, v)
    class(holder), intent(inout) :: me
    integer, dimension(:), intent(in) :: v
    me%n = me%n + sum(v)
  end subroutine put_array

  subroutine run()
    type(holder) :: h
    integer :: raw(2,3)

    raw = reshape([1, 2, 3, 4, 5, 6], [2, 3])

    ! Discriminating actual is the ARRAY-INQUIRY intrinsic SIZE -> INTEGER
    ! scalar, so the generic must select put_scalar.
    call h%put(size(raw))

    ! Discriminating actual is the ARRAY-TRANSFORM intrinsic RESHAPE ->
    ! INTEGER array, so the generic must select put_array.
    call h%put(reshape(raw, [6]))

    print '(A,I0)', 'N=', h%n
    if (h%n == 6 + 21) then
      print '(A)', 'PASS'
    else
      print '(A)', 'FAIL'
      stop 1
    end if
  end subroutine run

end module gap_intrinsic_array_actual_mod

program gap_intrinsic_array_actual
  use gap_intrinsic_array_actual_mod
  implicit none
  call run()
end program gap_intrinsic_array_actual
