! gap_rename_alias_kind_selector_host_variant_value_variant.F90 — 判别变体
!
! 判别轴: intrinsic-module 的 KIND 参数 (ISO_FORTRAN_ENV 的 INT64) 是一个
!   【值为 8 的 INTEGER 命名常量】(F2018 16.10.2), 因此它必须作为【名字】
!   在每一个读取点解析出那个值 —— 而不只是在 PARAMETER 的初始化式里。
!
! 为什么需要这个变体: 本条目在磁盘上的症状是
!     static f2c_i4 ik = int64;
! 一个"看起来只是 PARAMETER 声明纹理"的问题。由此有两条显然的代理修法:
!   ① 在发射 PARAMETER 声明的地方, 若渲染结果是一个裸标识符, 就换成它的
!      kind 数值 —— 修的是【声明纹理】, 不是名字解析;
!   ② 在扫描单元之前, 把 ISO_FORTRAN_ENV 的 kind 参数种进常量表 ——
!      修的是【常量表内容】, 而常量表只被初始化式那一侧读。
!   两条代理都能让本条目原来的症状消失, 却只覆盖命名常量求值这一条路。
!   本变体把同一个名字放在【三个不同的读取点】, 任一代理修法都会在其中之一
!   露出:
!     (a) 程序单元里 CONTAINS 子程序的表达式 —— 经宿主关联看到宿主
!         PARAMETER, 走语句 lowering, 完全不经过常量表 ⇒ 代理②发出裸名字;
!     (b) 模块级 PARAMETER 的声明 —— 它的值只能来自实体表 (模块自己的
!         常量表里没有 int64 这个名字, 它根本不是 Fortran 声明的实体);
!     (c) 模块子程序里的表达式 —— 同一个模块常量在值上下文里的读取。
!   权威修法 (名字解析在实体表里查到值) 三处都发出 8。
!
! 与宿主变体的关系: 同一个名字解析路径 (经宿主关联可见的 PARAMETER) 与
!   同一个实体 (ISO_FORTRAN_ENV 的 INT64), 只是把读取点从「PARAMETER 的
!   初始化式」换成了「表达式的操作数」与「模块常量的声明」。
!
! 参考输出 (gfortran/ifort × i4/i8 一致):
!   M=16
!   K=16
!   int64 = 8, 两个 PARAMETER 都 = 8 ⇒ 8 + 8 = 16 (两处一致)。
!
! Fortran:   通过 (stdout: M=16 / K=16)
! alforce:   通过 (修复后; 只修 PARAMETER 声明纹理/只种常量表的代理修法
!                   在 (a) 或 (b)/(c) 上失败)

module gap_ras_hv_value_mod
  use, intrinsic :: iso_fortran_env, only: int64
  implicit none
  public :: mk, mod_show

  ! (b) A MODULE constant whose VALUE is the intrinsic-module kind
  ! parameter.  The module's own constant table holds no ``int64`` — it is
  ! not an entity any Fortran source declares — so the value can only come
  ! from the intrinsic-module entity table.
  integer, parameter :: mk = int64

contains

  subroutine mod_show()
    integer :: m
    ! (c) The same module constant, read in a VALUE context.
    m = mk + int64
    print '(A,I0)', 'M=', m
  end subroutine mod_show

end module gap_ras_hv_value_mod

program gap_ras_hv_value
  use, intrinsic :: iso_fortran_env, only: int64
  use gap_ras_hv_value_mod, only: mk, mod_show
  implicit none

  ! The host unit's PARAMETER, whose value is the intrinsic-module kind
  ! parameter — visible inside the CONTAINS child by host association.
  integer, parameter :: ik = int64

  call mod_show()
  call show()

contains

  subroutine show()
    integer :: k
    ! (a) Both operands are named constants of VALUE 8: ``ik`` by host
    ! association, ``int64`` straight from the intrinsic module.  Neither
    ! is a declaration with storage — a reference reads the value (F2018
    ! 19.3.1: a named constant has no storage of its own).
    k = ik + int64
    print '(A,I0)', 'K=', k
  end subroutine show

end program gap_ras_hv_value
