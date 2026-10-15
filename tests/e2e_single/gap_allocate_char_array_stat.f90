! gap_allocate_char_array_stat — ALLOCATE of a deferred-length CHARACTER
! array with STAT= must lower to code that COMPILES.
!
! 判别轴 = `allocate(character(len=<n>) :: v(<m>), stat=ios)` —— 带 STAT= 的
! CHARACTER 数组类型规格分配。这条语句在运行时降成两步:
!   ``v.resize(m)``      (拥有型入口, 返回 int = Fortran 状态)
!   ``v.resize_each(n)`` (逐元素设定长度, 返回 void)
! 只有第一步有值可赋给 STAT 变量, 第二步没有。把第二步也按
! ``ios = (guard, v.resize_each(n))`` 降级 ⇒ 逗号表达式类型是 void ⇒
! 赋给 ios 编不过。
!
! Fortran:   PASS (gfortran/ifort, 4 配置编译+运行, 打印 failures = 0)
! alforce:   FAIL (BUILD_FAIL — 生成码里 `error: void value not ignored as
!                   it ought to be`, 每条 resize_each 语句各一处)
!
! 只用标准可移植设施: 状态值本身不打印 (gfortran 是 5014, ifx 是 151), 只断言
! 标准要求的 SIGN (F2018 7.5.6.3: 已分配对象再分配是错误条件, STAT 得正值)。
! 已分配对象再分配之后**不读对象本身**: 两个参考编译器在"无其它变化"上不一致
! (实测 gfortran 13 会把元素长度改成新 type-spec 的 2, ifort 2021 保留原来的
! 4), 读它就是让这个用例比较两个参考编译器的差异, 而不是比较 alforce。
!
! 每条 ARM 都必须带 STAT=: 没有 STAT= 时再分配是错误条件本身, 两个参考编译器
! 都会终止程序 —— 那就不是一个可移植的用例了。

program gap_allocate_char_array_stat

  implicit none

  character(len=:), allocatable :: v(:)
  character(len=:), allocatable :: w(:)
  integer :: ios, ok, nbad

  nbad = 0

  ! -- (1) 首次分配: STAT == 0 ---------------------------------------------
  ios = -1
  allocate(character(len=4) :: v(3), stat=ios)
  ok = 0
  if (ios == 0) ok = 1
  print '(A,I0)', 'alloc ok   =', ok
  nbad = nbad + (1 - ok)

  ! -- (2) 类型规格的元素长度真的生效了: 写入/读回 --------------------------
  v(1) = 'abcd'
  v(2) = 'efgh'
  v(3) = 'ijkl'
  ok = 0
  if (v(1) == 'abcd' .and. v(2) == 'efgh' .and. v(3) == 'ijkl') ok = 1
  print '(A,I0)', 'values ok  =', ok
  nbad = nbad + (1 - ok)

  ! -- (3) 已分配对象再分配: STAT 得正值 (F2018 7.5.6.3) --------------------
  ! 只断言符号。对象本身在这里不被读取, 见文件头。
  ios = 0
  allocate(character(len=7) :: v(9), stat=ios)
  ok = 0
  if (ios > 0) ok = 1
  print '(A,I0)', 'realloc ok =', ok
  nbad = nbad + (1 - ok)

  ! -- (4) DEALLOCATE 之后再分配: 必须成功, 新的元素长度生效 ----------------
  ios = -1
  deallocate(v, stat=ios)
  ok = 0
  if (ios == 0) ok = 1
  print '(A,I0)', 'dealloc ok =', ok
  nbad = nbad + (1 - ok)

  ios = -1
  allocate(character(len=2) :: v(5), stat=ios)
  ok = 0
  if (ios == 0) ok = 1
  v(5) = 'zz'
  if (v(5) /= 'zz') ok = 0
  print '(A,I0)', 'again ok   =', ok
  nbad = nbad + (1 - ok)

  ! -- (5) 显式下界 + 元素长度: resize / set_lbound / resize_each 三件套 ------
  ! 下界不是 1 时, 这条语句在两次 resize 之间还要发一个 set_lbound —— 三者都
  ! 必须只在分配成功的分支里跑, 且其中只有 resize 有状态可写。
  ios = -1
  allocate(character(len=3) :: w(-1:1), stat=ios)
  ok = 0
  if (ios == 0) ok = 1
  w(-1) = 'abc'
  w(1) = 'xyz'
  if (w(-1) /= 'abc' .or. w(1) /= 'xyz') ok = 0
  print '(A,I0)', 'bound ok   =', ok
  nbad = nbad + (1 - ok)

  print '(A,I0)', 'failures   =', nbad

end program gap_allocate_char_array_stat
