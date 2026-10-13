! gap_char_case_named_constant_switch_variant — 判别变体 (强化测试, 不修改任何既有案例)
!
! 与主案例 `gap_char_case_named_constant_switch.f90` 是**同一条**根因
! (CHARACTER 的 SELECT CASE 被发成 C++ `switch`, 因为分派判据
! `_selects_on_character` 只读 `HirLiteral.lit_type`), 但把"非字面量"这一侧
! 从**具名常量**换成**常量表达式**, 用来否证"读名字 / 读符号表 / 读渲染文本"
! 的代理修法:
!
!   (a) case (backslash)     —— 具名常量 (主案例形态, 作对照; 名字可被符号表查到)
!   (b) case (achar(113))    —— 内建 CHARACTER 常量表达式: bound 是
!       HirFunctionCall, 无名字、无 lit_type, "bound 是 HirVariable 且其符号
!       是 CHARACTER" 的修法在这里落空 → switch → `switch quantity not an
!       integer`。
!   (c) case (pref // suff)  —— PARAMETER 拼接: bound 是 HirBinaryOp, 同上查不中。
!   (d) case ('c' // 'd')    —— 字面量拼接: 连 `lit_type` 也不在 bound 上。
!   (e) 只有 case default    —— 没有任何 case 值。此时"读 case 值的类型"这条
!       路线**无可读之物**, 只有读**选择表达式本身**的类型才判得出它是
!       CHARACTER 的 SELECT; 若判据退化成"看 case 值", 这里必然发出
!       `switch (c)` → 编不过。
!
! 判别轴 = **判据读的是"case 值"还是"选择表达式"**。主案例只证明"具名常量"
!   漏判; 本变体的 (b)(c)(d) 证明"常量表达式"同样漏判, (e) 进一步证明即便把
!   case 值改成读已解析类型也不够 —— 因为 Fortran 的权威是**控制表达式**
!   (gfortran: `c->ts = selector->ts`, case 值的类型由选择子派生, 类型不符直接
!   报错)。因此修复必须读 `stmt.expression` 的已解析类型 (`HirExpr.cpp_type`,
!   由 ExprTypeResolutionPass 在 lowering 前填好), 而不是读 `lit_type` / 名字 /
!   符号表 / `.render()` 文本 / 乃至 case 值的类型。
!
! 数值断言: 每支都比对**运行结果**(打印命中的 tag), 只求编译通过不算过。
!
! Fortran:  PASS (gfortran/ifort i4/i8 编译并运行, 打印 PASS, exit 0)
! alforce:  FAIL (BUILD_FAIL —— switch quantity not an integer)  [修复前]

module gap_ccnc_var
  implicit none
  character(len=*),parameter :: backslash = achar(92)
  character(len=*),parameter :: pref = 'a'
  character(len=*),parameter :: suff = 'b'
contains

  ! (a) 具名常量 + (b) 内建常量表达式, 选择子长度 1
  subroutine one(c, tag)
    character(len=1),intent(in)  :: c
    character(len=8),intent(out) :: tag
    select case (c)
    case (backslash)
       tag = 'named'
    case (achar(113))          ! 'q'
       tag = 'iqexpr'
    case default
       tag = 'other'
    end select
  end subroutine one

  ! (c) PARAMETER 拼接 + (d) 字面量拼接, 选择子长度 2
  subroutine two(c, tag)
    character(len=2),intent(in)  :: c
    character(len=8),intent(out) :: tag
    select case (c)
    case (pref // suff)        ! 'ab'
       tag = 'pconcat'
    case ('c' // 'd')          ! 'cd'
       tag = 'lconcat'
    case default
       tag = 'other'
    end select
  end subroutine two

  ! (e) 只有 case default —— 没有任何 case 值可读
  subroutine only_default(c, tag)
    character(len=1),intent(in)  :: c
    character(len=8),intent(out) :: tag
    select case (c)
    case default
       tag = 'nodef'
    end select
  end subroutine only_default

end module gap_ccnc_var

program gap_char_case_named_constant_switch_variant
  use gap_ccnc_var
  implicit none
  character(len=8) :: t
  integer          :: nbad

  nbad = 0

  call one(achar(92), t)
  if (t /= 'named')  nbad = nbad + 1

  call one('q', t)
  if (t /= 'iqexpr') nbad = nbad + 1

  call one('x', t)
  if (t /= 'other')  nbad = nbad + 1

  call two('ab', t)
  if (t /= 'pconcat') nbad = nbad + 1

  call two('cd', t)
  if (t /= 'lconcat') nbad = nbad + 1

  call two('xy', t)
  if (t /= 'other')   nbad = nbad + 1

  call only_default('z', t)
  if (t /= 'nodef')   nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_char_case_named_constant_switch_variant
