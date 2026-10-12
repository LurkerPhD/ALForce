! gap_whole_array_use_in_internal_proc_variant.f90
!
! 判别变体 — 同根因(src/hir/array_use.py 的整数组使用判定必须沿 scope 链
! 归属), 换一组结构参数, 避免把修复钉死在原案例的形态上.
!
! 与 gap_whole_array_use_in_internal_proc.f90 的差异(每一条都是原案例
! 没有覆盖的):
!   * 声明单元是**文件级 SUBROUTINE**, 不是 module 里的过程;
!   * 数组是 rank 2, 原案例是 rank 1;
!   * 整数组内建换成一个逻辑归约 any(), 原案例是 all();
!   * 内部过程声明自己的**同形局部量**, 宿主数组靠宿主关联解析.
!
! 判别轴(修好的判定必须同时做到):
!   判定把引用归到**声明它的** unit 桶里 —— 引用发生在子程序 go 里, 而
!   go 自己并不声明 flags; 只有沿 scope 链 [go, flags_probe] 归属, 消费者
!   (decl_resolution._mark_local_inline_arrays)在查 flags_probe 的桶时才
!   看得见. 把引用归到"引用所在 unit"(或只对 module→子过程 这一种形态
!   归属)的修法在本案例上仍然看不见 —— flags 被判为"从未整数组使用"而
!   转成内联存储的 farrs, 而 any() 只有 `const arr<T,N>&` 重载, g++ 报
!   "is not derived from 'const f2c::arr<...>'", 编译失败.
!
! 宿主体内对 flags 只有逐元素引用(do 循环里的 flags(i,j)), 所以唯一让它
! 必须留在 arr 的就是 go 里那一次整数组 any() —— 这也是本案例的判别力
! 来源.
!
! 自检: error_cnt 必须为 0, 且打印 'PASS'、退出码 0.

subroutine flags_probe(error_cnt)
  implicit none
  integer, intent(out) :: error_cnt

  logical, dimension(2, 3) :: flags
  integer :: i, j

  error_cnt = 0
  do j = 1, 3
    do i = 1, 2
      flags(i, j) = .true.
    end do
  end do

  call go()

  contains

    subroutine go()
      ! 宿主关联的 flags 在这里被当整数组用: 声明单元是 flags_probe,
      ! 而这次引用只出现在它的内部过程里.
      if (any(flags)) then
        print '(A)', 'PASS'
      else
        print '(A)', 'FAIL'
        error_cnt = error_cnt + 1
      end if
    end subroutine go

end subroutine flags_probe


program gap_whole_array_use_in_internal_proc_variant
  implicit none

  integer :: error_cnt

  call flags_probe(error_cnt)
  print '(A,I0)', 'error_cnt=', error_cnt

end program gap_whole_array_use_in_internal_proc_variant
