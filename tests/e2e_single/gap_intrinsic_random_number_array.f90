! gap_intrinsic_random_number_array — `CALL RANDOM_NUMBER(HARVEST)` with an
! ARRAY harvest (F2018 16.9.157) must draw ONE value PER ELEMENT, in array
! element order.  The runtime declared only scalar overloads, so the array
! bound the scalar body `random_number(R&)`, which does
! `r = static_cast<R>(t)` — one scalar draw spread over the array.  For a
! rank-1 `arr<T,1>` that assignment silently produced all zeros; for a rank-2
! `arr<T,2>` the same body did not even compile (`no matching constructor for
! arr<float,2>(f2c_r4&)`).  Minimal reproducer:
!
!   real :: x(3)
!   call random_number(x)
!   write(*,*) x            ! gfortran: three uniform values;  alforce: 0 0 0
!
! 判别轴 = 数组 harvest 是否按元素抽取。语义权威 = `src/runtime/intrinsics.h`
! (运行时内建实现) + F2018 16.9.157; 生成器状态是 `f2c::_rng_state()`, 与
! `RANDOM_SEED` 复位的同一份处理器状态。
!
! 自检只断言与处理器无关的不变量: 每个元素落在 [0,1) 内; 1000 个元素不全相等
! (抽取一次再整体赋值 ⇒ 全等); 均值落在 0.4..0.6 (1000 个均匀样本的均值标准差
! 约 0.0091, 该区间约 11 sigma, 因此不是运气断言); 重抽后过半元素变化。绝不与
! 具体数值比较 —— 默认种子是 processor dependent 且不可复现, gfortran 与
! alforce 本来就应给出不同序列。
!
! 覆盖: 秩1 real 数组 (报告中的最小复现)、秩2 real 数组 (列主序逐元素)、
! 模块静态数组 (farrs 容器, 与 arr 不同的实现, 同一机制)、real(kind=8) 数组
! (不同元素 kind)、标量对照组 (今天已经正确, 必须保持正确)。
! 注意: 未覆盖 `CALL RANDOM_NUMBER(可分配/假定形状数组)` —— 那是描述符镜像
! (`fortran_array`), 没有 data()/capacity() 形状, 今天同样编不过, 属于另一个
! 根因, 不在本用例内。
!
! Fortran:  PASS
! alforce:  FAIL (BUILD_FAIL — no matching constructor for arr<float,2>(f2c_r4&))

module rn_mod
  implicit none
  real :: gm(64)
end module rn_mod

program gap_intrinsic_random_number_array
  use rn_mod
  implicit none
  integer, parameter :: n = 1000
  integer, parameter :: ns = 2000
  real :: a(n), save_a(n), b(40, 25), s, save_s
  real(kind=8) :: d(n)
  integer :: i, j, ok, ndiff, nbad
  real :: total, mean

  nbad = 0

  ! ── (1) rank-1 array: the reported reproducer ───────────────────
  call random_number(a)

  ok = 1
  do i = 1, n
     if (a(i) < 0.0 .or. a(i) >= 1.0) ok = 0
  end do
  print *, 'r1 array in [0,1)   :', ok
  nbad = nbad + (1 - ok)

  ndiff = 0
  do i = 2, n
     if (a(i) /= a(1)) ndiff = ndiff + 1
  end do
  ok = 0
  if (ndiff > n / 2) ok = 1
  print *, 'r1 elements differ  :', ok
  nbad = nbad + (1 - ok)

  total = 0.0
  do i = 1, n
     total = total + a(i)
  end do
  mean = total / real(n)
  ok = 0
  if (mean > 0.4 .and. mean < 0.6) ok = 1
  print *, 'r1 mean in 0.4-0.6  :', ok
  nbad = nbad + (1 - ok)

  ! ── (2) a re-draw must move the array ───────────────────────────
  do i = 1, n
     save_a(i) = a(i)
  end do
  call random_number(a)

  ndiff = 0
  do i = 1, n
     if (a(i) /= save_a(i)) ndiff = ndiff + 1
  end do
  ok = 0
  if (ndiff > n / 2) ok = 1
  print *, 'r1 redraw differs   :', ok
  nbad = nbad + (1 - ok)

  ! ── (3) rank-2 array: one draw per element, column-major order ──
  call random_number(b)

  ok = 1
  do j = 1, 25
     do i = 1, 40
        if (b(i, j) < 0.0 .or. b(i, j) >= 1.0) ok = 0
     end do
  end do
  print *, 'r2 array in [0,1)   :', ok
  nbad = nbad + (1 - ok)

  ndiff = 0
  do j = 1, 25
     do i = 1, 40
        if (b(i, j) /= b(1, 1)) ndiff = ndiff + 1
     end do
  end do
  ok = 0
  if (ndiff > n / 2) ok = 1
  print *, 'r2 elements differ  :', ok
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
  print *, 'r2 mean in 0.4-0.6  :', ok
  nbad = nbad + (1 - ok)

  ! ── (4) a different element kind (kind=8 explicitly) ────────────
  call random_number(d)

  ok = 1
  do i = 1, n
     if (d(i) < 0.0_8 .or. d(i) >= 1.0_8) ok = 0
  end do
  print *, 'r8 array in [0,1)   :', ok
  nbad = nbad + (1 - ok)

  ndiff = 0
  do i = 2, n
     if (d(i) /= d(1)) ndiff = ndiff + 1
  end do
  ok = 0
  if (ndiff > n / 2) ok = 1
  print *, 'r8 elements differ  :', ok
  nbad = nbad + (1 - ok)

  ! ── (5) the module static array (a different container class) ───
  call random_number(gm)

  ok = 1
  do i = 1, 64
     if (gm(i) < 0.0 .or. gm(i) >= 1.0) ok = 0
  end do
  print *, 'mod array in [0,1)  :', ok
  nbad = nbad + (1 - ok)

  ndiff = 0
  do i = 2, 64
     if (gm(i) /= gm(1)) ndiff = ndiff + 1
  end do
  ok = 0
  if (ndiff > 32) ok = 1
  print *, 'mod elements differ :', ok
  nbad = nbad + (1 - ok)

  ! ── (6) SCALAR control: correct today, must stay correct ────────
  ok = 1
  total = 0.0
  do i = 1, ns
     call random_number(s)
     if (s < 0.0 .or. s >= 1.0) ok = 0
     total = total + s
  end do
  print *, 'scalar in [0,1)     :', ok
  nbad = nbad + (1 - ok)

  mean = total / real(ns)
  ok = 0
  if (mean > 0.4 .and. mean < 0.6) ok = 1
  print *, 'scalar mean 0.4-0.6 :', ok
  nbad = nbad + (1 - ok)

  call random_number(save_s)
  ndiff = 0
  do i = 1, 100
     call random_number(s)
     if (s /= save_s) ndiff = ndiff + 1
  end do
  ok = 0
  if (ndiff > 90) ok = 1
  print *, 'scalar redraw differs:', ok
  nbad = nbad + (1 - ok)

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if
end program gap_intrinsic_random_number_array
