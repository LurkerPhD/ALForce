! gap_component_pointer_target_raw_variant — 判别「按被指向对象是不是哑元」打特判的代理修法
!
! 主案例(gap_component_pointer_target_raw)的判别轴是:
!   LHS = 数据指针**组件**(`a%next`), RHS = 数据指针**哑元**(`b`)。
! 一个只看 RHS"是不是裸的指针哑元"、或者"是不是 HirVariable"的代理修法,
! 足以让主案例通过 —— 但它并没有修好规则, 只是修好了主案例的**那一个实例**:
!
!   代理修法(按形状 / 按 is_dummy_param 判定 RHS): `a->next = &b` 变对,
!     但 `a%next => b%next`(RHS 是**组件**)仍降成 `a->next = &b->next`;
!   权威修法(按 RHS **指代什么**判定): 两种情况都绑成 `bind_ptr`,
!     因为 Fortran 的 `p => target` (F2018 10.2.2) 只问 target 是不是
!     一个指针对象, 不问它被拼写成什么形状。
!
! 本变体把主案例的形状**反过来**: RHS 是组件的指针组件(`b%next`), LHS 仍是
! 数据指针组件。它压住三件事 —— 三件事都必须在**同一处**规则上成立:
!   1) `a%next => b%next` —— RHS 是组件, 不是哑元;
!   2) 该赋值必须**共享**目标(别名): 改被指向对象的值必须能从 a%next 看见,
!      所以每个指针指向 value 互不相同的结点, 用值判定关联到的是哪一个
!      (不借助两实参 ASSOCIATED —— 那是另一个独立缺陷, 见
!      gap_pointer_component_assign, 不在本条目的判别轴上);
!   3) 同一模块里保留主案例的哑元形态, 使两种形状在同一文件内共存。
!
! 对照: 同模块里 LHS 用**数据指针变量**(`w`)而非组件, 说明规则与 LHS 的
! 拼写无关 —— 它读的是 RHS 指代什么。
!
! Fortran:  PASS (gfortran/ifort, i4/i8 编译并运行, 打印自检结果, exit 0)
! alforce(修复后): PASS
! alforce(只修哑元形态的代理修法): FAIL (BUILD_FAIL —— `a->next = &b->next`)

module gap_cptr_variant_mod
  implicit none

  type :: node
    integer :: value = 0
    type(node), pointer :: next => null()
  end type node

contains

  ! RHS 是**组件的**数据指针组件: a%next => b%next
  subroutine relink_comp(a, b)
    type(node), pointer :: a
    type(node), pointer :: b
    a%next => b%next
  end subroutine relink_comp

  ! RHS 是**哑元**的数据指针哑元(主案例形态): a%next => b
  subroutine relink_dummy(a, b)
    type(node), pointer :: a
    type(node), pointer :: b
    a%next => b
  end subroutine relink_dummy

  ! LHS 是**变量**而非组件: w => a%next
  subroutine take_next(a, w)
    type(node), pointer :: a
    type(node), pointer :: w
    w => a%next
  end subroutine take_next

end module gap_cptr_variant_mod

program gap_component_pointer_target_raw_variant
  use gap_cptr_variant_mod
  implicit none
  type(node), pointer :: a, b, c, d, w

  allocate(a)
  allocate(b)
  allocate(c)
  allocate(d)
  a%value = 1
  b%value = 2
  c%value = 42
  d%value = 5

  ! ── 1) LHS 是组件, RHS 是变量: b%next => c (指向 value=42 的结点) ──
  b%next => c
  if (.not. associated(b%next)) then
    write(*,'(A)') 'variant: FAIL b%next not associated'
    call exit(1)
  end if
  if (b%next%value /= 42) then
    write(*,'(A,I0)') 'variant: FAIL b%next wrong target, got ', b%next%value
    call exit(1)
  end if

  ! ── 2) RHS 是组件: a%next => b%next, a%next 必须也指到 c(value=42) ──
  call relink_comp(a, b)
  if (.not. associated(a%next)) then
    write(*,'(A)') 'variant: FAIL a%next not associated (comp RHS)'
    call exit(1)
  end if
  if (a%next%value /= 42) then
    write(*,'(A)') 'variant: FAIL comp RHS took the wrong address'
    call exit(1)
  end if
  ! 共享: 改 c 的值, a%next 必须看得见
  c%value = 7
  if (a%next%value /= 7) then
    write(*,'(A,I0)') 'variant: FAIL comp RHS not shared, got ', a%next%value
    call exit(1)
  end if

  ! ── 3) RHS 是哑元(主案例形态): b%next => d; a%next 仍指 c ──
  call relink_dummy(b, d)
  if (b%next%value /= 5) then
    write(*,'(A,I0)') 'variant: FAIL d not bound, got ', b%next%value
    call exit(1)
  end if
  if (a%next%value /= 7) then
    write(*,'(A)') 'variant: FAIL a%next no longer targets c'
    call exit(1)
  end if

  ! ── 4) LHS 是变量, RHS 是组件: w => a%next, 于是 w 与 a%next 同指 c ──
  call take_next(a, w)
  if (.not. associated(w)) then
    write(*,'(A)') 'variant: FAIL w not associated'
    call exit(1)
  end if
  c%value = 99
  if (w%value /= 99 .or. a%next%value /= 99) then
    write(*,'(A,I0)') 'variant: FAIL not sharing a%next, got ', w%value
    call exit(1)
  end if
  ! w 与 b%next(指 d)必须仍是两个不同的目标
  d%value = 123
  if (w%value /= 99) then
    write(*,'(A)') 'variant: FAIL w collapsed onto d'
    call exit(1)
  end if

  write(*,'(A)') 'gap_component_pointer_target_raw_variant: PASS (7, 99)'
  deallocate(a)
  deallocate(b)
  deallocate(c)
  deallocate(d)
end program gap_component_pointer_target_raw_variant
