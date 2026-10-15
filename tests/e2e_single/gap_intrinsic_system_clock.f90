! gap_intrinsic_system_clock — SYSTEM_CLOCK is a STANDARD intrinsic
! SUBROUTINE (F2018 16.9.189) with three OPTIONAL arguments; it must lower to
! the runtime, not be treated as an external procedure.
!
! 判别轴 = 标准内建 `SYSTEM_CLOCK` 未登记在 `FORTRAN_INTRINSIC_TO_C` /
! `BUILTIN_ARG_STRATEGY`, 因而 `CALL SYSTEM_CLOCK(...)` 落到用户过程路径,
! 合成 `F2C_ABI_PROC(system_clock)(&c, &rate)` —— 该符号没有任何定义
! ⇒ 链接失败 (`undefined reference to system_clock_`)。
! 语料: 015-wannier90 src/io.F90 `call system_clock(c0, rate)` /
! `call system_clock(c1)`。
!
! 自检只断言标准固定的不变量, 绝不依赖绝对墙钟值(那既不可复现, 也是
! 处理器相关的): COUNT_RATE 为正; COUNT 非负且不超过 COUNT_MAX;
! COUNT 随时间不减; COUNT_MAX 是该 INTEGER 类型的最大值; 三个实参全部
! 省略也合法。
!
! Fortran:  PASS
! alforce:  FAIL (BUILD_FAIL — undefined reference to `system_clock_')

program gap_intrinsic_system_clock
  implicit none
  integer :: c0, c1, rate, cmax, nbad
  integer(kind=8) :: k0, k1, krate

  nbad = 0

  ! (1) all three arguments present
  call system_clock(c0, rate, cmax)
  print *, 'count_rate positive     :', rate > 0
  print *, 'count_max positive      :', cmax > 0
  print *, 'count within [0, max]   :', c0 >= 0 .and. cmax >= c0
  print *, 'count_max is the type max:', cmax == huge(c0)
  if (rate <= 0) nbad = nbad + 1
  if (cmax <= 0) nbad = nbad + 1
  if (c0 < 0 .or. cmax < c0) nbad = nbad + 1
  if (cmax /= huge(c0)) nbad = nbad + 1

  ! (2) the other two arguments omitted — COUNT alone
  call system_clock(c1)
  print *, 'count not decreasing    :', c1 >= c0
  if (c1 < c0) nbad = nbad + 1

  ! (3) a 64-bit clock (COUNT and COUNT_RATE share their kind)
  call system_clock(k0, krate)
  k1 = 0
  call system_clock(k1)
  print *, 'i8 count_rate positive  :', krate > 0
  print *, 'i8 count not decreasing :', k1 >= k0
  if (krate <= 0) nbad = nbad + 1
  if (k0 < 0) nbad = nbad + 1
  if (k1 < k0) nbad = nbad + 1

  ! (4) every argument omitted is a legal call
  call system_clock()

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if
end program gap_intrinsic_system_clock
