! gap_intrinsic_random_seed — RANDOM_SEED is a STANDARD intrinsic SUBROUTINE
! (F2018 16.9.158); it must lower to the runtime, not be treated as an
! external procedure.
!
! 判别轴 = 标准内建 `RANDOM_SEED` 未登记在 `FORTRAN_INTRINSIC_TO_C` /
! `BUILTIN_ARG_STRATEGY`, 因而 `CALL RANDOM_SEED()` 落到用户过程路径, 合成
! `F2C_ABI_PROC(random_seed)()` —— 该符号没有任何定义 ⇒ 链接失败
! (`undefined reference to random_seed_`)。
! 语料: 015-wannier90 src/readwrite.F90 / src/wannierise.F90 的
! `call random_seed()`。
!
! 自检只断言与处理器无关的东西: `CALL RANDOM_SEED()` 把随机状态交回处理器的
! 默认初始状态(F2018 16.9.158; 默认状态本身是 processor dependent 且不可
! 复现, 所以这里绝不与某个具体数值比较), 复位之后 RANDOM_NUMBER 仍必须是一个
! 可用的 [0,1) 均匀源 —— 2000 个标量样本全部落在 [0,1) 内, 且样本均值落在
! 0.4..0.6 (2 个均匀分布样本均值的标准差约 0.0065, 该区间约 15 sigma,
! 因此这不是运气断言)。复位后可再次调用, 且 DOUBLE PRECISION 形式同样有效。
!
! 只画标量: `CALL RANDOM_NUMBER(数组)` 是另一个独立缺陷(生成的
! `f2c::random_number(x)` 把数组留成全零, 最小复现在报告里), 不属于本用例的
! 根因, 因此不在这里断言 —— 一个用例一条根因。
!
! Fortran:  PASS
! alforce:  FAIL (BUILD_FAIL — undefined reference to `random_seed_')

program gap_intrinsic_random_seed
  implicit none
  integer, parameter :: n = 2000
  real :: u, u1, total, mean
  real(kind=8) :: d
  integer :: nbad, i, ndiff
  logical :: anybad

  nbad = 0

  ! (1) the form the corpora call: no arguments at all.  RED today.
  call random_seed()

  ! (2) the reset must leave a working uniform [0,1) generator
  anybad = .false.
  ndiff = 0
  total = 0.0
  u1 = -1.0
  do i = 1, n
     call random_number(u)
     if (u < 0.0 .or. u >= 1.0) anybad = .true.
     if (i == 1) u1 = u
     if (u /= u1) ndiff = ndiff + 1
     total = total + u
  end do
  mean = total / real(n)
  ! Only the INVARIANTS are printed: the drawn values themselves differ on
  ! every run (that is what an unreproducible default state means), and the
  ! harness compares stdout byte for byte.
  print *, 'all samples in [0,1)  :', .not. anybad
  print *, 'mean within 0.4-0.6   :', (mean > 0.4) .and. (mean < 0.6)
  print *, 'draws differ from x(1):', ndiff > n / 2
  if (anybad) nbad = nbad + 1
  if (mean <= 0.4 .or. mean >= 0.6) nbad = nbad + 1
  if (ndiff <= n / 2) nbad = nbad + 1

  ! (3) callable again after draws have happened
  call random_seed()
  call random_number(u)
  print *, 'draw after 2nd reset  :', (u >= 0.0) .and. (u < 1.0)
  if (u < 0.0 .or. u >= 1.0) nbad = nbad + 1

  ! (4) the DOUBLE PRECISION form of the same intrinsic
  call random_seed()
  call random_number(d)
  print *, 'i8 in [0,1)           :', d >= 0.0_8 .and. d < 1.0_8
  if (d < 0.0_8 .or. d >= 1.0_8) nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if
end program gap_intrinsic_random_seed
