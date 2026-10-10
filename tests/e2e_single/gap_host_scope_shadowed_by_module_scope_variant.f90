! gap_host_scope_shadowed_by_module_scope_variant.f90
!   判别变体 of tests/e2e_single/gap_host_scope_shadowed_by_module_scope.f90.
!
! 同名根因的**判别轴**: 模块作用域那个同名实体与宿主声明**类型相同**。
!
!   模块作用域:  integer :: p = 100          <- 与宿主的 p **同为 INTEGER**
!                real    :: scale = 2.5      <- 与宿主的 scale 类型不同 (CHARACTER)
!   宿主 outer:  character(len=4), intent(in) :: scale  (遮蔽模块的 REAL scale)
!                integer :: p = 40                   (遮蔽模块的 INTEGER p=100)
!   内部 inner:  **自己没有任何声明** (lookup_current 为空), 只有宿主一跳之隔
!
! Fortran 名字解析 (F2018 19.3): 宿主关联优先于模块作用域 —— 只看**名字**,
! 与两侧类型是否相同无关。所以 inner 里的 `p` 是 outer 的 40 (输出 41),
! `scale` 是 outer 的 'abcd'。
!
! 【为什么需要这个变体 —— 它抓住的代理修法, 基础案例抓不到】
!   本 bug 的症状是"模块那个同名符号类型不对 → 表达式无类型 (H008)"。最自然的
!   代理修法是**按类型轴打补丁**: "模块同名符号的类型和宿主不一致时, 改用宿主链"
!   (等价于 "类型算不出来才回退宿主")。实测该代理:
!     * 基础案例**通过** —— 它的模块 `p` 是 `type(json_value)`, 与宿主的
!       INTEGER 不同, 代理判据恰好命中, 于是回退宿主; 生成的代码是对的,
!       基础案例对这条代理**完全没有辨别力**;
!     * 本变体**失败** —— 模块的 `p` 与宿主的 `p` 同为 INTEGER, 类型轴给不出
!       任何信号, 代理判据判成"不是遮蔽", 于是 inner 里的 `p` 被渲染成
!       `F2C_ABI_MODULE(gap_hsv_mod, p)` (=100) → 输出 101, 参考实现是 41 => DIFF。
!   只有按 Fortran 的**名字**解析顺序 (本单元 -> 宿主链 -> 模块作用域) 判定的
!   修复才能同时通过两者。判别依据是**值与类型无关**, 所以必须让两侧同型。
!
! 语义权威: 名字解析顺序由 Fortran 标准固定 (F2018 19.3), 不由两侧类型是否
!   相同决定; 宿主链是 ScopedSymbolTable 的权威记录 (symbol_collector 采集),
!   类型解析与 lowering 都读它, 不得各自重算或按类型反推。
!
! Fortran:   通过 (gfortran/ifort 编译并运行; inner_scale=abcd / inner_p=41)
! alforce:   在本修复 (宿主关联优先于模块作用域, 按名字而非类型) 上通过

module gap_hsv_mod
  implicit none

  integer :: p = 100          ! 与宿主 outer 的 p 同型 -> 判别轴
  real    :: scale = 2.5      ! 与宿主 outer 的 scale 不同型 -> 覆盖另一条路径

  abstract interface
     subroutine cb(p, scale)
       integer, intent(in) :: p
       real, intent(in) :: scale
     end subroutine cb
  end interface

contains

  subroutine outer(scale)
    character(len=4), intent(in) :: scale   ! 遮蔽模块的 REAL scale
    integer :: p                            ! 遮蔽模块的 INTEGER p (同型)
    p = 40
    call inner()
    print '(A,A)', 'outer_scale=', scale
    print '(A,I0)', 'outer_p=', p
  contains
    subroutine inner()
      ! 宿主遮蔽: 同型的 p 必须解析到 outer 的 40 (与模块的 100 类型相同,
      ! 类型轴无信号); scale 也必须解析到 outer 的 'abcd'。
      print '(A,A)', 'inner_scale=', scale
      print '(A,I0)', 'inner_p=', p + 1
    end subroutine inner
  end subroutine outer

end module gap_hsv_mod

program gap_host_scope_shadowed_by_module_scope_variant
  use gap_hsv_mod
  implicit none
  call outer('abcd')
  if (scale == 2.5 .and. p == 100) then
     print *, 'SELF-CHECK PASS'
  else
     print *, 'SELF-CHECK FAIL'
  end if
end program gap_host_scope_shadowed_by_module_scope_variant
