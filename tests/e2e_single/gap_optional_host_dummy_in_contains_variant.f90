! gap_optional_host_dummy_in_contains_variant
!
! 判别变体, 与 tests/e2e_single/gap_optional_host_dummy_in_contains.f90 配套。
! 基础案例钉的是缺陷轴本身(宿主 OPTIONAL 哑元, 非 CHARACTER, 使用被就地内联,
! 在 CONTAINS 子过程里裸引用 ⇒ 无可捕获的具名对象 ⇒ 裸名落进 lambda 体)。
! 本变体钉的是**判据的权威与作用域**: "这个被引用的名字是不是 OPTIONAL 哑元"
! 必须由**被降级单元自己的签名**(其 HirParam 列表)回答它自己的名字, 再按宿主
! 的**作用域 KEY** 逐级向上问宿主(host_chain / lookup_in_key); 绝不允许由
! 一个**按名字索引**的表(项目级名字集合, 或"按名字查当前作用域")回答。
!
! 结构的要害: 本文件两个宿主各含一个**同名、同 arity**的子过程 `work`, 而两张
! `work` 的声明面不同 ——
!   * hosta 把 `y` 声明为**宿主自己的 OPTIONAL 哑元**, 子过程 work 裸引用它;
!   * hostb 的子过程 work **自己声明局部量 `y`**(与 hosta 的哑元同名),
!     hostb 作用域里根本没有 `y`。
! 符号表按 (file_id, 单元名) 键作用域, 两个 `work` 共用一张声明表; 于是:
!
!   ① 项目级/文件级 "这些名字是 OPTIONAL 哑元" 的**名字集合**: 命中 hosta 的
!      `y` ⇒ hostb 的 work 里那个**局部量** `y` 也被降级成
!      `*static_cast<f2c_i4*>(_p_y)` —— hostb 的 work 没有 `_p_y` ⇒ BUILD_FAIL。
!   ② "按名字查当前作用域"(lookup_current): hosta 的 work 反而读到**同表里
!      hostb 的局部量 `y`**(非 OPTIONAL)⇒ 判定"不是可选哑元" ⇒ hosta 的 work
!      发出裸名 `y`(宿主里没有这个具名对象)⇒ 'y' was not declared ⇒ BUILD_FAIL。
!   ③ 从名字的外形/出现位置反推: 同 ①, 把 hostb 的局部量当成可选哑元。
!
! 正确实现下两臂都必须成立: hosta 的 work 经**宿主作用域 KEY** 得到"是 OPTIONAL
! 哑元"⇒ 内联 `present_(_p_y)` / `*static_cast<f2c_i4*>(_p_y)`; hostb 的 work
! 在自身上下文未声明 y、宿主作用域也没有 y ⇒ 渲染成那个具名局部对象 `y`(由
! 子过程的 `[&]` 捕获)。单一臂无法区分"修复正确"与"修复过宽"。
!
! 实测: 本文件在当前修复下 4 配置全 PASS, stdout 与 gfortran 一致; 装上 ① 或 ②
! 后立刻 BUILD_FAIL(其中 ② 打在 hosta 一臂, ① 打在 hostb 一臂)。
!
! Fortran:  PASS (gfortran 编译并运行, 打印自检结果, exit 0)
! alforce:  PASS (修复后; 修复前 hosta 的 work 里 `y` 未声明 ⇒ BUILD_FAIL)

module gap_optional_host_dummy_in_contains_variant_m
  implicit none

contains

  ! ── 宿主 1: `y` 是宿主自己的 OPTIONAL 哑元, 被 CONTAINS 子过程裸引用 ──
  ! 缺陷轴; 判定必须来自宿主作用域(按 KEY), 因为宿主体内没有 `y` 的具名对象。
  subroutine hosta(n, y)
    integer, intent(in)  :: n
    integer, intent(out), optional :: y

    call work()

  contains

    subroutine work()
      if (present(y)) y = n * 10
    end subroutine work

  end subroutine hosta

  ! ── 宿主 2: 同名子过程 work **自己**声明局部量 `y`, 宿主作用域里没有 y ──
  ! 任何按名字回答 "is y optional" 的判据都会误判这一臂的 `y`。
  subroutine hostb(n, b)
    integer, intent(in)  :: n
    integer, intent(out) :: b

    call work()

  contains

    subroutine work()
      integer :: y
      y = n * 5
      b = y
    end subroutine work

  end subroutine hostb

end module gap_optional_host_dummy_in_contains_variant_m


program gap_optional_host_dummy_in_contains_variant

  use gap_optional_host_dummy_in_contains_variant_m
  implicit none

  integer :: a, b, ok

  a = -1
  b = -1
  call hosta(5, a)
  call hostb(5, b)

  ok = 0
  if (a == 50) ok = ok + 1
  if (b == 25) ok = ok + 1

  if (ok == 2) then
    write (*, '(A,I0,A,I0,A,I0,A)') &
        'gap_optional_host_dummy_in_contains_variant: PASS a=', a, ' b=', b, &
        ' (', ok, '/2)'
  else
    write (*, '(A,I0,A,I0,A,I0,A)') &
        'gap_optional_host_dummy_in_contains_variant: FAIL a=', a, ' b=', b, &
        ' (', ok, '/2)'
    stop 1
  end if

end program gap_optional_host_dummy_in_contains_variant
