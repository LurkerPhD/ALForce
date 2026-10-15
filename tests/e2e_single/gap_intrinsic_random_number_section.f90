! gap_intrinsic_random_number_section — `CALL RANDOM_NUMBER(a(2:5))`: the
! HARVEST is an array SECTION, which the lowering spells as the section
! accessor's return value — a non-owning VIEW that is additionally an RVALUE
! (a temporary).  Every array-harvest overload takes its parameter as `X&`,
! so nothing can bind a temporary at all, and the call does not build.
! Minimal reproducer:
!
!   real :: a(6)
!   call random_number(a(2:5))   ! gfortran: a(2..5) uniform, a(1)/a(6) intact
!                                ! alforce: BUILD_FAIL — cannot bind non-const
!                                ! lvalue reference to an rvalue
!
! 判别轴 = 临时量 (section 视图) 能否作为 HARVEST, 且抽取是否走视图自己的
! 元素访问器 (下界/步长/列主序都由视图决定), 而不是一段连续裸缓冲。视图有三种
! 实现 (`f2c::arr<T,N>::slice_proxy`, 秩 N>1 的 `f2c::arrs_section<T,N>`, 描述符
! 镜像的 `f2c::fortran_array<T,N>::slice_view<R>`), 但它们暴露的是运行时同一套
! 「数组形操作数」契约 `size()` + `flat_elem(i)` (见 write.h 的
! has_size_and_bracket), 所以一个机制覆盖三种。
! 语义权威 = `src/runtime/intrinsics.h` + F2018 16.9.157 + `src/runtime/array_v2.h`
! (段视图的 _start/_count/_stride 与它的 flat_elem)。
!
! 自检只断言与处理器无关的不变量: 段内每个元素落在 [0,1) 内且不全相等; 段外
! 的哨兵元素 (-1.0) 一个都没被动过 (视图是别名, 越界写就落在这里); 步长段的
! 间隙元素也必须保持哨兵 (裸缓冲遍历会踩到它们); 二维段按列主序逐元素写入
! (整个矩形都被覆盖); 重抽后段内过半元素变化。绝不与具体数值比较。
!
! 覆盖: 一维连续段 (报告中的最小复现)、一维步长段 (stride 2, 间隙必须保留)、
! 二维段 (arrs_section, 同一机制的另一种实现)、可分配数组上的段
! (fortran_array::slice_view —— 既无 data()/capacity() 又是临时量)。
!
! Fortran:  PASS
! alforce:  FAIL (BUILD_FAIL — cannot bind non-const lvalue reference of type
!                   'slice_proxy&' to an rvalue)

program gap_intrinsic_random_number_section
  implicit none
  integer, parameter :: n = 8
  real :: a(n)
  real :: c(9)
  real :: b(4, 5)
  real, allocatable :: x(:)
  integer :: i, j, ok, nbad, ndiff

  nbad = 0

  ! ── (1) contiguous 1-D section: the reported reproducer.  The elements
  !        that are NOT in the section must be untouched ─────────────
  a = -1.0
  call random_number(a(2:5))

  ok = 1
  do i = 2, 5
     if (a(i) < 0.0 .or. a(i) >= 1.0) ok = 0
  end do
  if (a(1) /= -1.0 .or. a(6) /= -1.0 .or. a(7) /= -1.0 .or. a(8) /= -1.0) ok = 0
  print *, 'contig sec drawn    :', ok
  nbad = nbad + (1 - ok)

  ndiff = 0
  do i = 3, 5
     if (a(i) /= a(2)) ndiff = ndiff + 1
  end do
  ok = 0
  if (ndiff >= 3) ok = 1
  print *, 'contig sec differ   :', ok
  nbad = nbad + (1 - ok)

  ! ── (2) a re-draw of the same section must move it ──────────────
  a(2) = -1.0
  call random_number(a(2:5))
  ok = 0
  if (a(2) /= -1.0) ok = 1
  print *, 'contig redraw       :', ok
  nbad = nbad + (1 - ok)

  ! ── (3) STEPPED section a(1:7:2): the view's stride is 2, so the
  !        elements BETWEEN the section's own must stay sentinel.  A walk
  !        over a raw contiguous run would overwrite them ─────────────
  c = -1.0
  call random_number(c(1:7:2))

  ok = 1
  do i = 1, 7, 2
     if (c(i) < 0.0 .or. c(i) >= 1.0) ok = 0
  end do
  do i = 2, 8, 2
     if (c(i) /= -1.0) ok = 0
  end do
  if (c(9) /= -1.0) ok = 0
  print *, 'stepped sec drawn   :', ok
  nbad = nbad + (1 - ok)

  ndiff = 0
  do i = 1, 7, 2
     if (c(i) /= c(1)) ndiff = ndiff + 1
  end do
  ok = 0
  if (ndiff >= 3) ok = 1
  print *, 'stepped sec differ  :', ok
  nbad = nbad + (1 - ok)

  ! ── (4) 2-D section b(1:2,2:4) (an arrs_section temporary): every
  !        element of the rectangle in column-major order, the rest of b
  !        untouched ──────────────────────────────────────────────────
  b = -1.0
  call random_number(b(1:2, 2:4))

  ok = 1
  do j = 2, 4
     do i = 1, 2
        if (b(i, j) < 0.0 .or. b(i, j) >= 1.0) ok = 0
     end do
  end do
  do j = 1, 5
     do i = 3, 4
        if (b(i, j) /= -1.0) ok = 0
     end do
  end do
  if (b(1, 1) /= -1.0 .or. b(2, 1) /= -1.0 .or. b(1, 5) /= -1.0 .or. b(2, 5) /= -1.0) ok = 0
  print *, '2-d sec drawn       :', ok
  nbad = nbad + (1 - ok)

  ndiff = 0
  do j = 2, 4
     do i = 1, 2
        if (b(i, j) /= b(1, 2)) ndiff = ndiff + 1
     end do
  end do
  ok = 0
  if (ndiff >= 5) ok = 1
  print *, '2-d sec differ      :', ok
  nbad = nbad + (1 - ok)

  ! ── (5) a section of an ALLOCATABLE array: the view is the descriptor's
  !        own slice_view, which has neither data() nor capacity() ────
  allocate(x(6))
  x = -1.0
  call random_number(x(2:5))

  ok = 1
  do i = 2, 5
     if (x(i) < 0.0 .or. x(i) >= 1.0) ok = 0
  end do
  if (x(1) /= -1.0 .or. x(6) /= -1.0) ok = 0
  print *, 'alloc sec drawn     :', ok
  nbad = nbad + (1 - ok)

  ndiff = 0
  do i = 3, 5
     if (x(i) /= x(2)) ndiff = ndiff + 1
  end do
  ok = 0
  if (ndiff >= 3) ok = 1
  print *, 'alloc sec differ    :', ok
  nbad = nbad + (1 - ok)

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if
end program gap_intrinsic_random_number_section
