! gap_assumed_len_alloc_char_array_dummy_writable — an ALLOCATABLE array dummy of
! ASSUMED element length (CHARACTER(LEN=*), DIMENSION(:), ALLOCATABLE) must reach
! the generated callee as the CALLER's own allocatable array, so the body's
! ALLOCATE / element assignment / ALLOCATED / DEALLOCATE act on it.
!
! 判别轴 = 哑元是 `character(len=*), dimension(:), allocatable`(假定长度 + 可分配)。
! 它有两张面, 缺一不可, 因为声明本身同时说了两件事:
!   * 元素长度是**运行期值**(由实参给出) —— 这是可读写的元素视图那一面; 且
!   * 它是**可分配对象** —— 被调用方的 ALLOCATE/DEALLOCATE/ALLOCATED 作用在**实参**
!     上(F2018 15.5.2.4, 没有 copy-back)。
! 生成端只给了第一面(`f2c::fstrs_view` 是只读视图): 于是镜像里的 `vec.resize(3)`
! /`allocated(vec)`/`vec.deallocate()` 没有成员可落 ⇒ 编不过。
!
! CONTROL 臂 = ①元素长度形式换成 `len=:`(延迟长度, 可分配) —— 同一段 body,
! 今天就是 PASS 的(gap_alloc_char_array_dummy_abi 已钉住); ②换成 `len=4`
! (固定长度, 可分配) —— 同样 PASS。两条对照臂与红臂的差别只有"元素长度形式",
! 所以 RED 只可能来自 `len=*` 这一条轴, 而不是"可分配字符数组哑元"整体。
!
! Source: benchmark/016-json-fortran/json-fortran/src/json_value_module.F90:9485
!   subroutine json_get_string_vec(json, me, vec)
!     character(kind=CK,len=*),dimension(:),allocatable,intent(out) :: vec
!     allocate(vec(0))                                ! 6712: no member 'resize'
!     ... vec(i) = cval ...                           ! (callback)
!     if (json%exception_thrown .and. allocated(vec)) deallocate(vec)  ! 6737/6738
! 调用链(json_file_module.F90:1911 → json_value_module.F90:9485)每一跳的哑元都是
! 这个形状, 所以 arm A2 也照抄了"哑元转发给哑元"这一跳。
!
! Fortran:   PASS (gfortran 编译+运行, 打印 PASS; ifort 本机未装)
! alforce:   FAIL (BUILD_FAIL — 'class f2c::fstrs_view' has no member named
!                  'resize'; no matching function for call to 'allocated' /
!                  'deallocate')

module gap_ala_m
  implicit none
  ! 模块级可分配数组 ⇒ 它自己就是描述符对象, 调用点原样按地址转交。
  ! (F2018 C.10.6: len=* 可分配哑元的实参不得是延迟长度类型, 所以实参只能用
  !  固定长度的可分配数组。)
  character(len=5), dimension(:), allocatable :: gv_star
  character(len=4), dimension(:), allocatable :: gv_const
  character(len=:), dimension(:), allocatable :: gv_deferred
contains

  ! ── 红臂 A: len=* + allocatable ────────────────────────────────────
  subroutine fill_star(vec)
    character(len=*), dimension(:), allocatable, intent(out) :: vec
    integer :: i
    allocate(vec(3))
    do i = 1, 3
      vec(i) = 'abcd'
    end do
    if (allocated(vec)) then
      if (size(vec) /= 3) deallocate(vec)
    end if
  end subroutine fill_star

  ! ── 红臂 A2: 同一个哑元形状, 原样转交给 fill_star(corpus 的那一跳) ──
  subroutine forward_star(vec)
    character(len=*), dimension(:), allocatable, intent(out) :: vec
    call fill_star(vec)
    if (allocated(vec)) then
      if (size(vec) /= 3) deallocate(vec)
    end if
  end subroutine forward_star

  ! ── 对照臂 B: 元素长度形式 len=:, 其余与 A 逐字相同 ────────────────
  subroutine fill_deferred(vec)
    character(len=:), dimension(:), allocatable, intent(out) :: vec
    integer :: i
    allocate(character(len=5) :: vec(3))
    do i = 1, 3
      vec(i) = 'abcd'
    end do
    if (allocated(vec)) then
      if (size(vec) /= 3) deallocate(vec)
    end if
  end subroutine fill_deferred

  ! ── 对照臂 C: 元素长度形式 len=4, 其余与 A 逐字相同 ────────────────
  subroutine fill_const(vec)
    character(len=4), dimension(:), allocatable, intent(out) :: vec
    integer :: i
    allocate(vec(3))
    do i = 1, 3
      vec(i) = 'abcd'
    end do
    if (allocated(vec)) then
      if (size(vec) /= 3) deallocate(vec)
    end if
  end subroutine fill_const

  subroutine report(name, n, elen, v1, ok)
    character(len=*), intent(in) :: name
    integer, intent(in) :: n, elen
    character(len=*), intent(in) :: v1
    logical, intent(inout) :: ok
    print '(a,a,i1,a,i1,a,a,a)', name, ' size=', n, ' len=', elen, ' [', v1, ']'
    if (n /= 3 .or. elen /= 5 .or. v1 /= 'abcd ') ok = .false.
  end subroutine report
end module gap_ala_m

program gap_assumed_len_alloc_char_array_dummy_writable
  use gap_ala_m
  implicit none
  logical :: ok
  integer :: i

  ok = .true.

  ! A2: 哑元 → 哑元 转交(corpus 的调用链形状)
  allocate(gv_star(0))
  call forward_star(gv_star)
  do i = 1, size(gv_star)
    call report('star-fwd ', size(gv_star), len(gv_star(i)), gv_star(i), ok)
  end do

  ! A: 直接调用
  call fill_star(gv_star)
  do i = 1, size(gv_star)
    call report('star     ', size(gv_star), len(gv_star(i)), gv_star(i), ok)
  end do
  print '(a,i1)', 'star alloc? ', merge(1, 0, allocated(gv_star))

  ! B: 对照(len=:)
  allocate(character(len=5) :: gv_deferred(0))
  call fill_deferred(gv_deferred)
  do i = 1, size(gv_deferred)
    call report('deferred ', size(gv_deferred), len(gv_deferred(i)), &
                gv_deferred(i), ok)
  end do

  ! C: 对照(len=4) —— 元素长度是 4, 只核对 size/内容
  allocate(gv_const(0))
  call fill_const(gv_const)
  print '(a,a,i1,a,i1,a,a,a)', 'const    ', ' size=', size(gv_const), ' len=', &
        len(gv_const(1)), ' [', gv_const(1), ']'
  if (size(gv_const) /= 3 .or. len(gv_const(1)) /= 4 &
       .or. gv_const(1) /= 'abcd') ok = .false.

  if (ok) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if
end program gap_assumed_len_alloc_char_array_dummy_writable
