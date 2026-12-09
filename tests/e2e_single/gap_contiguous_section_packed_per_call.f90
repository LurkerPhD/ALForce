! gap_contiguous_section_packed_per_call — a CONTIGUOUS whole-array section
! (`h%coef(:,:,:,j)`, trailing index scalar) passed as the actual for an
! explicit-shape dummy must not be materialised into a fresh full-size copy on
! every call.  Two assertions in one program pin BOTH directions:
!
!   1. COST: the C++ side must finish the call loop in bounded CPU time.  The
!      reference does it in ~6e-5 s; the generated code copies the whole slab
!      per call and needs seconds to minutes.
!   2. SEMANTICS: a genuinely STRIDED section (`h%coef(:,1:n:2,:,1)`) must
!     still be packed correctly — its values must reach the callee in order.
!     This is the discriminator against a wrong fix: "never pack" would pass
!     (1) and fail (2).
!
! 生产周期: benchmark 026-bspline-fortran, stem src/bspline_oo_module.f90
! 失败类型: CRASHED (suite exited 8) — stack_size_test_oo TIMEOUT.
!
! 观测 (生产): `stack_size_test_oo` (n=90) 参考构建 0.13s, 混编构建 >120s 不结束.
! 单 stem 归因: 只把 bspline_oo_module 的对象换回 Fortran 编译(其余仍为
! alforce 产物)后 0.13s. 同一处单变量 A/B(只把 evaluate_3d 里那一处
! `f2c::copy_array_value<3>` 换成直接取元素指针)>120s → 0.14s.
!
! 机制: Fortran 侧 `me%bcoef(:,:,:,1)` 是**连续**段; 被调方 db3val_default 的
! `bcoef(nx,ny,nz)` / db3val_multi 的 `bcoef(:,:,:,:)` 都按连续缓冲接收.
! 参考编译器直接传地址, 每次调用 O(1). 生成端把该段一律当"需要 pack 的段",
! 每次调用 `copy_array_value<3>` 出一份 nx*ny*nz 的临时数组: 语义正确, 但
! 每次调用 O(数组大小). 生产里每次 evaluate 复制 90^3 个 double ≈ 5.8MB.
!
! 正确修法必须区分连续性: 连续段传地址(成本 O(1)), 跨步段仍须打包(语义).
! 本案例的两个断言分别守住这两边.
!
! Fortran: PASS (4 配置编译+运行, 打印 PASS, stderr 为空).
! alforce: FAIL (C++ 侧 CPU 时间断言失败 — 每调用复制整块).

module msec
  implicit none
contains

  ! 显式形状哑元: 按连续缓冲接收, 与 db3val 系列的 bcoef 同形.
  subroutine slab_sum(v, nx, ny, nz, k, acc)
    integer, intent(in) :: nx, ny, nz, k
    real(8), intent(in) :: v(nx,ny,nz)
    real(8), intent(out) :: acc
    integer :: i, j, l
    acc = 0.0d0
    do l = 1, k
      do j = 1, k
        do i = 1, k
          acc = acc + v(i,j,l)
        end do
      end do
    end do
  end subroutine slab_sum

end module msec

program gap_contiguous_section_packed_per_call
  use msec
  implicit none

  type :: holder
    real(8), allocatable :: coef(:,:,:,:)
  end type holder

  type(holder) :: h
  integer, parameter :: n = 64, k = 4, ncall = 4000
  real(8) :: acc, t0, dt, one
  integer :: it, i, j, jj, l
  logical :: ok

  allocate(h%coef(n,n,n,2))
  do jj = 1, 2
    do l = 1, n
      do j = 1, n
        do i = 1, n
          h%coef(i,j,l,jj) = real(i + 10*j + 100*l + 1000*jj, 8)
        end do
      end do
    end do
  end do

  ! 一次「j=1、j=2 各一半」调用所累加到的值和.
  one = 0.0d0
  do jj = 1, 2
    do l = 1, k
      do j = 1, k
        do i = 1, k
          one = one + real(i + 10*j + 100*l + 1000*jj, 8)
        end do
      end do
    end do
  end do

  ! (1) 连续段的调用成本.
  acc = 0.0d0
  call cpu_time(t0)
  do it = 1, ncall
     call run(h, 1 + mod(it, 2), acc)
  end do
  call cpu_time(dt)
  dt = dt - t0

  ok = abs(acc - real(ncall/2,8)*one) < 0.5d0

  ! (2) 跨步段必须仍然被正确打包.
  call strided_ok(h, ok)

  ! 不打印 dt 本身: 它的数值文本两侧永远不同(参考 ~1e-4 s), 会把一个
  ! 修复后的案例永久钉成 DIFF. 只有"是否在界内"参与输出.
  print *, 'fast_enough', dt < 1.5d0
  print *, 'values_ok', ok
  if (ok .and. dt < 1.5d0) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if

contains

  ! 连续切片 h%coef(:,:,:,j) 作为实际参数. 该段内存连续, 不需要打包.
  subroutine run(h, j, acc)
    type(holder), intent(in) :: h
    integer, intent(in) :: j
    real(8), intent(inout) :: acc
    real(8) :: a
    call slab_sum(h%coef(:,:,:,j), n, n, n, k, a)
    acc = acc + a
  end subroutine run

  ! 跨步切片 h%coef(:,1:n:2,:,1): 第二维只取奇数列, 不连续, 必须打包.
  subroutine strided_ok(h, ok)
    type(holder), intent(in) :: h
    logical, intent(inout) :: ok
    real(8) :: a, ref
    integer :: i, j, l
    call slab_sum(h%coef(:,1:n:2,:,1), n, n/2, n, k, a)
    ref = 0.0d0
    do l = 1, k
      do j = 1, k
        do i = 1, k
          ref = ref + h%coef(i, 2*j-1, l, 1)
        end do
      end do
    end do
    ok = ok .and. abs(a - ref) < 0.5d0
  end subroutine strided_ok

end program gap_contiguous_section_packed_per_call
