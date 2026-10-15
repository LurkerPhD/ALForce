! gap_allocate_char_scalar_stat — ALLOCATE of a deferred-length CHARACTER
! SCALAR with STAT= must lower to code that COMPILES.
!
! 判别轴 = `allocate(character(len=<n>) :: s, stat=ios)` —— 标量形态的
! CHARACTER 类型规格分配 (数组形态是 gap_allocate_char_array_stat)。标量没有
! 形状, 所以这条语句只发一次 resize: ``s.resize(n)``。而 ``s`` 声明成
! 延迟长度的 CHARACTER 标量, 运行时类型是 ``f2c::fortran_char``, 它的
! ``resize`` 返回 **void** —— 与 ``f2c::arr::resize`` 返回 int 不同。
! 把这次 resize 也按 ``ios = (guard, s.resize(n))`` 降级 ⇒ 逗号表达式类型是
! void ⇒ 赋给 ios 编不过。
!
! Fortran:   PASS (gfortran/ifort, 4 配置编译+运行, 打印 failures = 0)
! alforce:   FAIL (BUILD_FAIL — error: void value not ignored as it ought to be)
!
! 只用标准可移植设施: 状态值本身不打印 (gfortran 是 5014, ifx 是 151), 只断言
! 标准要求的 SIGN (F2018 7.5.6.3)。标量形态下两个参考编译器在"无其它变化"上
! 也一致 (实测: 再分配失败后 str 仍是 'abcd'), 所以这里可以顺带断言对象未变。

program gap_allocate_char_scalar_stat

  implicit none

  character(len=:), allocatable :: str
  integer :: ios, ok, nbad

  nbad = 0

  ! -- (1) 首次分配: STAT == 0, 长度生效 --------------------------------
  ios = -1
  allocate(character(len=4) :: str, stat=ios)
  ok = 0
  if (ios == 0) ok = 1
  str = 'abcd'
  if (str /= 'abcd') ok = 0
  print '(A,I0)', 'alloc ok   =', ok
  nbad = nbad + (1 - ok)

  ! -- (2) 已分配对象再分配: STAT 得正值, 且对象"无其它变化" --------------
  ios = 0
  allocate(character(len=2) :: str, stat=ios)
  ok = 0
  if (ios > 0) ok = 1
  if (str /= 'abcd') ok = 0
  print '(A,I0)', 'realloc ok =', ok
  nbad = nbad + (1 - ok)

  ! -- (3) DEALLOCATE 之后再分配: 必须成功 -------------------------------
  ios = -1
  deallocate(str, stat=ios)
  ok = 0
  if (ios == 0) ok = 1
  print '(A,I0)', 'dealloc ok =', ok
  nbad = nbad + (1 - ok)

  ios = -1
  allocate(character(len=2) :: str, stat=ios)
  ok = 0
  if (ios == 0) ok = 1
  str = 'zz'
  if (str /= 'zz') ok = 0
  print '(A,I0)', 'again ok   =', ok
  nbad = nbad + (1 - ok)

  print '(A,I0)', 'failures   =', nbad

end program gap_allocate_char_scalar_stat
