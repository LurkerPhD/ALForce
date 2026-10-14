! gap_character_result_var_section_read_variant — 判别变体(强化测试,非弱化)。
!
! 主案例 gap_character_result_var_section_read 判的是: CHARACTER 函数结果变量被
! **section 读取**时发 Fortran 原名(发射作用域里根本没这个名字), 而同一变量的
! section 写 / 整变量读 / prologue 赋值都发 `_ret_<name>_`。主案例固定了三种悬空读
! 语境(调用实参 / 赋值右端 / 比较)与两种声明形状(显式 `result(low)` 与函数名即
! 结果变量)——但两种都是**标量**结果。
!
! 本变体排除的是**最显然的那条代理修法**: 在 `_lower_substring_ref` 里照抄
! `_rename_ret_target` / `_lower_substring_assign` 里看得见的条件阶梯
! (`raw_name == ctx.unit_name` / `ctx.result_name` / `ctx.parent_unit_name` /
! `ctx.entry_names`)硬拼 `_ret_<name>_`, 或者干脆写 `f"_ret_{name}_"`,而不是去消费
! 那唯一的结果变量映射 `_ret_var_name`。这条代理**能通过主案例**(标量结果确实叫
! `_ret_<name>_`)。
!
! 判别轴 = **结果的秩**。 `_ret_var_name` 对**数组值结果**回答 None —— 数组结果没有
! 标量 `_ret_<name>_` 槽位; 它由函数头绑定到隐藏结果缓冲区, 再在函数体里物化成一个
! **与结果变量同名**的 body-local 视图(`f2c::array<f2c::fstring<3>> shade(...)`)。
! 于是:
!   * 正确实现(读 `_ret_var_name` 这一个真源)⇒ 发 `shade(i)({1, 1})` ⇒ 编得过;
!   * 条件阶梯代理 ⇒ 函数名即结果变量时发 `_ret_shade_(i)({1, 1})` ⇒ 从未声明 ⇒ BUILD_FAIL;
!   * `f"_ret_{name}_"` 代理 ⇒ 显式 RESULT 子句(`result(r)`, 名字与函数名不同)时发
!     `_ret_r_(i)({1, 1})` ⇒ 从未声明 ⇒ BUILD_FAIL。
! 两种形状都钉在这里, 所以两条代理都过不了本变体。这与主案例是**同一个权威**
! (结果变量名→C++ 名字的映射), 不是另一族缺陷: 主案例判"这个映射存在却没被读",
! 本变体判"读的是映射本身, 还是它的一个标量特例"。
!
! 另有一组真负数控制, 钉住映射的**另一侧**:
!   (c) 同一批数组结果**整元素读**本就正确 —— 缺口只在 section 读路径;
!   (d) 一个**与所在 MODULE 同名**的哑元(`subroutine tagged(gap_crv_variant_mod, out)`),
!       模块名在其自身过程的作用域里不是任何实体, 它就是个普通哑元。把结果变量映射
!       写成"凡与外围单元同名者皆重命名"的修法会把它发成 `_ret_gap_crv_variant_mod_`
!       ⇒ 从未声明 ⇒ BUILD_FAIL。该子程序的 section **读与写**都在, 因为这条过度
!       声明同时存在于 substring-写的目标映射里。
!   (e) **同一过度声明的宿主函数侧**: CONTAINS 子过程若把自己的哑元取成宿主函数的
!       名字, 内层声明依 F2018 19.3.1 遮蔽外层, 所以引用是子过程自己的哑元 —— 不是
!       宿主的 `_ret_<host>_`(后者也不在子 lambda 的作用域里)。只按"父单元是不是
!       函数?"加守卫的修法仍会在这里失败：它只排除了 MODULE/PROGRAM/SUBROUTINE
!       父, 没有排除"这个名字在**本单元**里有声明"。
!
! Fortran:                     PASS (4 配置编译+运行, 打印 PASS)
! 本修复(读 `_ret_var_name` + 两处守卫): PASS
! 条件阶梯代理:                BUILD_FAIL (`_ret_shade_` was not declared)
! `f"_ret_{name}_"` 代理:      BUILD_FAIL (`_ret_r_` was not declared)
! 只加"父是函数"守卫:          BUILD_FAIL (发 `_ret_f_` / 悬空的 module-named 哑元)

module gap_crv_variant_mod
  implicit none
contains

  ! (a) The function's OWN NAME is the result variable, and the result is an
  !     ARRAY.  A section READ of an element must name the body-local view
  !     (which carries the function's name), never a scalar `_ret_` slot.
  pure function shade(str)
    character(len=*), intent(in) :: str
    character(len=3)             :: shade(2)
    character(len=1)             :: probe
    integer                      :: i
    shade(1) = str
    shade(2) = str
    probe = 'Q'
    do i = 1, 2
      ! section READ of an ARRAY-valued result, as a CALL argument
      if (index(shade(i)(1:1), probe) > 0) shade(i)(1:1) = '.'
    end do
  end function shade

  ! (b) ARRAY result behind an explicit RESULT clause, so the result variable's
  !     own name differs from the function's.  Catches a proxy that spells
  !     `_ret_<result-name>_`.
  pure function dotted(str) result(r)
    character(len=*), intent(in) :: str
    character(len=3)             :: r(2)
    r(1) = str
    r(2) = str
    ! section READ of an ARRAY-valued result, as an assignment RHS: the last
    ! character of element 1 becomes the first character of element 2.
    r(2)(1:1) = r(1)(3:3)
  end function dotted

  ! (c) Control: the same array results read element-WHOLE (never by section).
  pure function keep(str) result(r)
    character(len=*), intent(in) :: str
    character(len=3)             :: r(2)
    character(len=3)             :: t
    r(1) = str
    r(2) = str
    t = r(1)
    r(2) = t
  end function keep

  ! (d) Control: a dummy whose name IS the enclosing MODULE's name.  A module
  !     is not an entity inside its own procedures' scope, so this is an
  !     ordinary dummy and its C++ spelling is its own identifier.  It pins the
  !     OTHER side of the result-variable mapping: a parent-clause fix that
  !     claims every name equal to the enclosing unit's name would rename this
  !     dummy to a `_ret_` slot no declaration creates.  Both halves of the
  !     section path are exercised on it — READ and WRITE — because the same
  !     over-claim exists in the substring-WRITE target mapping.
  subroutine tagged(gap_crv_variant_mod, out)
    character(len=4), intent(inout) :: gap_crv_variant_mod
    character(len=2), intent(out)   :: out
    gap_crv_variant_mod(1:1) = 'Z'        ! section WRITE of a module-named dummy
    out = gap_crv_variant_mod(1:2)        ! section READ of a module-named dummy
  end subroutine tagged

  ! (e) The host-FUNCTION half of the same over-claim.  A CONTAINS child whose
  !     DUMMY carries the host function's own name shadows it (F2018 19.3.1),
  !     so the reference is the child's dummy — not the host's `_ret_<host>_`
  !     (which is also not in the child lambda's scope).  A fix that guards the
  !     parent clause only by "is the parent a function?" still fails here.
  function shad(x) result(r)
    real, intent(in) :: x
    real             :: r
    character(len=4) :: w
    character(len=2) :: o
    r = x
    w = 'wxyz'
    call shadow(w, o)
    if (o /= 'wx') r = -1.0
  contains
    subroutine shadow(shad, out)
      character(len=4), intent(in)  :: shad    ! dummy SHADOWS the host function
      character(len=2), intent(out) :: out
      out = shad(1:2)                          ! section READ of the shadowing dummy
    end subroutine shadow
  end function shad

end module gap_crv_variant_mod

program gap_character_result_var_section_read_variant
  use gap_crv_variant_mod
  implicit none
  character(len=3) :: a(2)
  character(len=2) :: c
  character(len=4) :: dstr
  integer          :: nbad

  nbad = 0

  a = shade('QRS')                 ! (a) own-name array result, section READ
  if (a(1) /= '.RS') nbad = nbad + 1
  if (a(2) /= '.RS') nbad = nbad + 1

  a = dotted('QSR')                ! (b) RESULT-clause array result, section READ
  if (a(1) /= 'QSR') nbad = nbad + 1
  if (a(2) /= 'RSR') nbad = nbad + 1

  a = keep('xyz')                  ! (c) control: array result read whole
  if (a(1) /= 'xyz') nbad = nbad + 1
  if (a(2) /= 'xyz') nbad = nbad + 1

  c = '  '
  dstr = 'wxyz'
  call tagged(dstr, c)             ! (d) control: module-named dummy, section RW
  if (c /= 'Zx') nbad = nbad + 1

  if (shad(2.0) /= 2.0) nbad = nbad + 1   ! (e) control: host-named child dummy

  if (nbad == 0) then
    print *, 'PASS'
  else
    print *, 'FAIL', nbad
  end if
end program gap_character_result_var_section_read_variant
