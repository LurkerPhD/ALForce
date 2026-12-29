! Forwarding an ALLOCATABLE, INTENT(OUT) CHARACTER(:) dummy whose Fortran
! identifier differs from its emitted C++ name (mixed-case like `OutList` or
! C++-escaped like `count`) to a `CHARACTER(*), ALLOCATABLE :: Ary(:)` callee.
!
! On entry, the INTENT(OUT) allocatable dummy (`f2c::array<f2c::fstring<0>, 1,
! f2c::abi>&`) is deallocated (`dtype.elem_len = 0`, `span = 0`). When
! forwarding it as an actual argument, `_call_slot._length` tries to recover
! the declared/hidden character length instead of querying the unallocated
! descriptor, but compares `expr.name == dname` where `expr.name` keeps the
! original Fortran spelling (e.g. `'OutList'`, `'count'`) while `dname` is the
! lowercased/escaped emitted C++ name (`'outlist'`, `'count_'`). The mismatch
! falls back to `f2c::char_array_elem_len(outlist)` -> `f2c::abi_call`, which
! passes element length 0 to the allocator; subsequent writes see zero-width
! elements and caller reads overrun heap memory.
!
! Reproduces openfast HydroDyn_Output.f90 (`HDOut_GetChannels` -> `AllocAry`
! -> `AllCAry1`), which corrupted channels `HydroFxi`/`HydroFyi`/`HydroFzi` in
! `MHK_RM1_Floating_wNacDrag`.
module gap_alloc_char_mixedcase_mod
  implicit none
  integer, parameter :: ChanLen = 20
contains
  subroutine AllCAry1(Ary, n)
    character(*), allocatable :: Ary(:)
    integer, intent(in) :: n
    allocate(Ary(n))
    Ary = ''
  end subroutine AllCAry1

  subroutine fill_fixed_mixedcase(UserOutputs, OutList)
    character(ChanLen), intent(in) :: UserOutputs(:)
    character(ChanLen), allocatable, intent(out) :: OutList(:)
    integer :: i, n
    n = size(UserOutputs)
    call AllCAry1(OutList, n)
    do i = 1, n
      OutList(i) = UserOutputs(i)
    end do
  end subroutine fill_fixed_mixedcase

  subroutine fill_assumed_mixedcase(UserOutputs, OutList)
    character(*), intent(in) :: UserOutputs(:)
    character(*), allocatable, intent(out) :: OutList(:)
    integer :: i, n
    n = size(UserOutputs)
    call AllCAry1(OutList, n)
    do i = 1, n
      OutList(i) = UserOutputs(i)
    end do
  end subroutine fill_assumed_mixedcase

  subroutine fill_escaped_name(UserOutputs, count)
    character(ChanLen), intent(in) :: UserOutputs(:)
    character(ChanLen), allocatable, intent(out) :: count(:)
    integer :: i, n
    n = size(UserOutputs)
    call AllCAry1(count, n)
    do i = 1, n
      count(i) = UserOutputs(i)
    end do
  end subroutine fill_escaped_name
end module gap_alloc_char_mixedcase_mod

program gap_alloc_char_array_mixedcase_dummy_len
  use gap_alloc_char_mixedcase_mod
  implicit none
  character(ChanLen) :: src(3)
  character(ChanLen), allocatable :: a(:), b(:), c(:)
  logical :: ok_a, ok_b, ok_c

  src(1) = 'HydroFxi'
  src(2) = 'HydroFyi'
  src(3) = 'HydroFzi'

  call fill_fixed_mixedcase(src, a)
  ok_a = allocated(a) .and. size(a) == 3 .and. len(a) == ChanLen
  if (ok_a) then
    ok_a = (a(1) == src(1)) .and. (a(2) == src(2)) .and. (a(3) == src(3))
  end if

  call fill_assumed_mixedcase(src, b)
  ok_b = allocated(b) .and. size(b) == 3 .and. len(b) == ChanLen
  if (ok_b) then
    ok_b = (b(1) == src(1)) .and. (b(2) == src(2)) .and. (b(3) == src(3))
  end if

  call fill_escaped_name(src, c)
  ok_c = allocated(c) .and. size(c) == 3 .and. len(c) == ChanLen
  if (ok_c) then
    ok_c = (c(1) == src(1)) .and. (c(2) == src(2)) .and. (c(3) == src(3))
  end if

  print '(L1,1X,L1,1X,L1)', ok_a, ok_b, ok_c
  if (ok_a .and. ok_b .and. ok_c) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
    stop 1
  end if
end program gap_alloc_char_array_mixedcase_dummy_len
