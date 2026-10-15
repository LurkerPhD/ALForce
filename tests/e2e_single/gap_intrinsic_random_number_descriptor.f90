! gap_intrinsic_random_number_descriptor — `CALL RANDOM_NUMBER(HARVEST)` where
! HARVEST is bound to the native-Fortran DESCRIPTOR mirror
! (`f2c::fortran_array<T,Rank>`, which generated code spells
! `f2c::array<T,N,abi>`) — an ALLOCATABLE local, a module ALLOCATABLE array,
! or an assumed-shape dummy.  That is a DIFFERENT container class from
! `f2c::arr`/`farrs`: it has a `data` FIELD (the gfortran layout) and no
! `data()` member, so the array-harvest overload — keyed on the container
! shape `data()`+`capacity()` — does not match it, and the call falls through
! to the SCALAR template, whose body is `r = static_cast<R>(t)`.  There is no
! conversion from a real to a descriptor, so the call does not even build.
! Minimal reproducer:
!
!   real, allocatable :: x(:)
!   allocate(x(5))
!   call random_number(x)      ! gfortran: five uniform values
!                              ! alforce: BUILD_FAIL — no matching
!                              ! constructor for fortran_array<float,1>(f2c_r4&)
!
! 判别轴 = HARVEST 是否要求容器提供「按列主序平坦遍历自己的元素」这一能力;
! 语义权威 = `src/runtime/intrinsics.h` (内建实现) + F2018 16.9.157 (每个元素
! 抽一次, 按数组元素顺序) + `src/runtime/fortran_descriptor.h` (描述符镜像,
! 它自己的寻址权威是 `_elem_ptr`, 即 `fill` 已用的同一平坦遍历; 运行时对
! 「数组形操作数」的统一拼写是 `size()` + `flat_elem(i)`, 见 write.h 的
! has_size_and_bracket 与同一头文件里 slice_view 的同名成员)。
!
! 自检只断言与处理器无关的不变量: 每个元素落在 [0,1) 内; 元素不全相等 (只抽一次
! 再整体赋值 ⇒ 全等); 均值落在 0.4..0.6; 重抽后过半元素变化。绝不与具体数值比较
! —— 默认种子是 processor dependent 且不可复现。假定形状哑元的臂还断言调用方
! 看到的元素真的被写入 (描述符是原地寻址, 不是拷贝)。
!
! 覆盖: 可分配一维局部数组 (报告中的最小复现)、模块可分配数组、假定形状
! 一维哑元 (写回)、假定形状二维哑元 (列主序逐元素)、重新 ALLOCATE 后的数组。
! 刻意不覆盖非 1 下界 (ALLOCATE(x(0:9))) —— 那是描述符 dim 记录的另一个独立
! 缺陷 (set_lbound 只移动 lbound 而不移动 ubound, 于是 size()=ub-lb+1 比分配
! 出的元素多一个), 与 RANDOM_NUMBER 无关, 不属本用例的根因。实测: `x = 0.0`
! 单个语句 (完全不含 RANDOM_NUMBER) 就会 ASan heap-buffer-overflow。
!
! Fortran:  PASS
! alforce:  FAIL (BUILD_FAIL — no matching constructor for
!                   fortran_array<float,1>(f2c_r4&))

module rnd_desc_mod
  implicit none
  real, allocatable :: gm(:)
end module rnd_desc_mod

program gap_intrinsic_random_number_descriptor
  use rnd_desc_mod
  implicit none
  integer, parameter :: n = 1000
  real, allocatable :: x(:)
  real :: a(n)
  real :: b(40, 25)
  integer :: i, j, ok, nbad, ndiff
  real :: total, mean

  nbad = 0

  ! ── (1) ALLOCATABLE local, rank 1: the reported reproducer ──────
  allocate(x(n))
  x = 0.0
  call random_number(x)

  ok = 1
  do i = 1, n
     if (x(i) < 0.0 .or. x(i) >= 1.0) ok = 0
  end do
  print *, 'alloc r1 in [0,1)   :', ok
  nbad = nbad + (1 - ok)

  ndiff = 0
  do i = 2, n
     if (x(i) /= x(1)) ndiff = ndiff + 1
  end do
  ok = 0
  if (ndiff > n / 2) ok = 1
  print *, 'alloc r1 differ     :', ok
  nbad = nbad + (1 - ok)

  total = 0.0
  do i = 1, n
     total = total + x(i)
  end do
  mean = total / real(n)
  ok = 0
  if (mean > 0.4 .and. mean < 0.6) ok = 1
  print *, 'alloc r1 mean 0.4-0.6:', ok
  nbad = nbad + (1 - ok)

  ! ── (2) the module ALLOCATABLE array ────────────────────────────
  allocate(gm(64))
  gm = 0.0
  call random_number(gm)

  ok = 1
  do i = 1, 64
     if (gm(i) < 0.0 .or. gm(i) >= 1.0) ok = 0
  end do
  print *, 'module in [0,1)     :', ok
  nbad = nbad + (1 - ok)

  ndiff = 0
  do i = 2, 64
     if (gm(i) /= gm(1)) ndiff = ndiff + 1
  end do
  ok = 0
  if (ndiff > 32) ok = 1
  print *, 'module differ       :', ok
  nbad = nbad + (1 - ok)

  ! ── (3) assumed-shape dummy, rank 1: the write must reach the
  !        caller's storage (the descriptor addresses IT, not a copy) ──
  a = 0.0
  call draw_r1(a)

  ok = 1
  do i = 1, n
     if (a(i) < 0.0 .or. a(i) >= 1.0) ok = 0
  end do
  print *, 'dummy r1 in [0,1)   :', ok
  nbad = nbad + (1 - ok)

  ndiff = 0
  do i = 2, n
     if (a(i) /= a(1)) ndiff = ndiff + 1
  end do
  ok = 0
  if (ndiff > n / 2) ok = 1
  print *, 'dummy r1 differ     :', ok
  nbad = nbad + (1 - ok)

  ! ── (4) assumed-shape dummy, rank 2 ─────────────────────────────
  b = 0.0
  call draw_r2(b)

  ok = 1
  do j = 1, 25
     do i = 1, 40
        if (b(i, j) < 0.0 .or. b(i, j) >= 1.0) ok = 0
     end do
  end do
  print *, 'dummy r2 in [0,1)   :', ok
  nbad = nbad + (1 - ok)

  ndiff = 0
  do j = 1, 25
     do i = 1, 40
        if (b(i, j) /= b(1, 1)) ndiff = ndiff + 1
     end do
  end do
  ok = 0
  if (ndiff > n / 2) ok = 1
  print *, 'dummy r2 differ     :', ok
  nbad = nbad + (1 - ok)

  total = 0.0
  do j = 1, 25
     do i = 1, 40
        total = total + b(i, j)
     end do
  end do
  mean = total / real(n)
  ok = 0
  if (mean > 0.4 .and. mean < 0.6) ok = 1
  print *, 'dummy r2 mean 0.4-0.6:', ok
  nbad = nbad + (1 - ok)

  ! ── (5) a RE-ALLOCATE to a different size: the descriptor is sized
  !        again (its old block released), so the draw must land on the
  !        NEW storage ──
  deallocate(x)
  allocate(x(128))
  x = 0.0
  call random_number(x)

  ok = 1
  do i = 1, 128
     if (x(i) < 0.0 .or. x(i) >= 1.0) ok = 0
  end do
  print *, 'resized in [0,1)    :', ok
  nbad = nbad + (1 - ok)

  ndiff = 0
  do i = 2, 128
     if (x(i) /= x(1)) ndiff = ndiff + 1
  end do
  ok = 0
  if (ndiff > 64) ok = 1
  print *, 'resized differ      :', ok
  nbad = nbad + (1 - ok)

  ! ── (6) the draw must WRITE, in place: the array is cleared first and
  !        every element must come back non-zero ──
  x = 0.0
  call random_number(x)
  ndiff = 0
  do i = 1, 128
     if (x(i) /= 0.0) ndiff = ndiff + 1
  end do
  ok = 0
  if (ndiff == 128) ok = 1
  print *, 'in-place write      :', ok
  nbad = nbad + (1 - ok)

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if

contains

  subroutine draw_r1(v)
    real, intent(inout) :: v(:)
    call random_number(v)
  end subroutine draw_r1

  subroutine draw_r2(v)
    real, intent(inout) :: v(:, :)
    call random_number(v)
  end subroutine draw_r2

end program gap_intrinsic_random_number_descriptor
