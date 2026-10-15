! gap_allocate_pointer_stat — ALLOCATE of a POINTER with STAT= must lower to
! code that COMPILES.
!
! 判别轴 = `allocate(<pointer>, stat=ios)`。POINTER 的 ALLOCATE 也走
! ``_resize_stmt``, 也就是把 resize 的返回值写进 STAT 变量; 但 POINTER 的两个
! 容器 (``f2c::ptr_array<T>`` 数组指针, ``f2c::scalar_ptr<T>`` 标量指针) 的
! ``resize`` 返回 **void** ⇒ ``ios = (guard, p.resize(n))`` 是 void 逗号表达式
! 赋给 int ⇒ 编不过。同一个缺陷的 CHARACTER 形态见
! gap_allocate_char_array_stat / gap_allocate_char_scalar_stat。
!
! Fortran:   PASS (gfortran/ifort, 4 配置编译+运行, 打印 failures = 0)
! alforce:   FAIL (BUILD_FAIL — error: void value not ignored as it ought to be)
!
! 断言的是 POINTER 特有的那条规则: 再分配一个已经关联的指针**不是**错误条件
! (F2018 7.5.6.3), STAT 取 0 —— 实测 gfortran 13 与 ifx 2021 都是 0 (同一个
! 程序里 ALLOCATABLE 的再分配才取正值)。这条规则是 POINTER 与 ALLOCATABLE 的
! 分界, 也是本用例区别于 ALLOCATABLE 形态用例的地方。

program gap_allocate_pointer_stat

  implicit none

  real, pointer :: pa(:)
  type :: t
    integer :: v
  end type
  type(t), pointer :: e
  integer :: ios, ok, nbad

  nbad = 0

  ! -- (1) 数组指针首次分配: STAT == 0, 元素可写可读 ----------------------
  ios = -1
  allocate(pa(3), stat=ios)
  ok = 0
  if (ios == 0) ok = 1
  pa(3) = 7.0
  if (pa(3) /= 7.0) ok = 0
  print '(A,I0)', 'array ok   =', ok
  nbad = nbad + (1 - ok)

  ! -- (2) 已关联的数组指针再分配: **不是**错误, STAT == 0 -----------------
  ios = -1
  allocate(pa(5), stat=ios)
  ok = 0
  if (ios == 0) ok = 1
  pa(5) = 9.0
  if (pa(5) /= 9.0) ok = 0
  print '(A,I0)', 'realloc ok =', ok
  nbad = nbad + (1 - ok)

  ! -- (3) 标量指针首次分配: STAT == 0, 分量可写可读 -----------------------
  ios = -1
  allocate(e, stat=ios)
  ok = 0
  if (ios == 0) ok = 1
  e%v = 42
  if (e%v /= 42) ok = 0
  print '(A,I0)', 'scalar ok  =', ok
  nbad = nbad + (1 - ok)

  ! -- (4) 已关联的标量指针再分配: 同样不是错误 ----------------------------
  ios = -1
  allocate(e, stat=ios)
  ok = 0
  if (ios == 0) ok = 1
  e%v = 7
  if (e%v /= 7) ok = 0
  print '(A,I0)', 'again ok   =', ok
  nbad = nbad + (1 - ok)

  print '(A,I0)', 'failures   =', nbad

end program gap_allocate_pointer_stat
