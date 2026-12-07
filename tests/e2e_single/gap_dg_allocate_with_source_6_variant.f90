! Discriminating variant for gap_dg_allocate_with_source_6.
! Separates the root-cause fix in _call_user_func.py (supporting CppIndirectCall
! alongside CppF2CAbiCall / CppFunctionCall across ARRAY_BUFFER, CHARACTER_BUFFER,
! and spec-expr formal alias binding) from rejected proxies:
!   1. Disabling DispatchKind.DYNAMIC for type-bound procedure calls (fails when
!      ext_t overrides base_t methods under class(base_t) polymorphism).
!   2. Handling only ARRAY_BUFFER at line 1247 (fails on CHARACTER_BUFFER
!      polymorphic TBPs and procedure pointers, and on spec-expr formal aliases).
!   3. Special-casing dynamic TBPs without procedure pointers (fails on fp_arr/fp_chr).

module gap_aws6_var_m
  implicit none

  type :: base_t
     integer :: n = 2
   contains
     generic :: get_arr => base_get_arr
     procedure :: base_get_arr
     procedure :: get_fixed_arr => base_get_fixed_arr
     procedure :: get_scaled_arr => base_get_scaled_arr
     procedure :: get_tag => base_get_tag
     procedure :: get_dyn_tag => base_get_dyn_tag
  end type base_t

  type, extends(base_t) :: ext_t
   contains
     procedure :: base_get_arr => ext_get_arr
     procedure :: get_fixed_arr => ext_get_fixed_arr
     procedure :: get_scaled_arr => ext_get_scaled_arr
     procedure :: get_tag => ext_get_tag
     procedure :: get_dyn_tag => ext_get_dyn_tag
  end type ext_t

  abstract interface
     function arr_iface(k) result(r)
       integer, intent(in) :: k
       real, dimension(k) :: r
     end function arr_iface

     function chr_iface() result(s)
       character(len=4) :: s
     end function chr_iface
  end interface

contains

  pure function base_get_arr(this) result(r)
    class(base_t), intent(in) :: this
    real, dimension(this%n) :: r
    integer :: i
    do i = 1, this%n
       r(i) = real(i)
    end do
  end function base_get_arr

  pure function ext_get_arr(this) result(r)
    class(ext_t), intent(in) :: this
    real, dimension(this%n) :: r
    integer :: i
    do i = 1, this%n
       r(i) = real(i) + 10.0
    end do
  end function ext_get_arr

  pure function base_get_fixed_arr(this) result(r)
    class(base_t), intent(in) :: this
    real, dimension(2) :: r
    r = [1.0, 2.0]
  end function base_get_fixed_arr

  pure function ext_get_fixed_arr(this) result(r)
    class(ext_t), intent(in) :: this
    real, dimension(2) :: r
    r = [2.5, 4.0]
  end function ext_get_fixed_arr

  pure function base_get_scaled_arr(this, k) result(r)
    class(base_t), intent(in) :: this
    integer, intent(in) :: k
    real, dimension(k) :: r
    integer :: i
    do i = 1, k
       r(i) = real(i) * 2.0
    end do
  end function base_get_scaled_arr

  pure function ext_get_scaled_arr(this, k) result(r)
    class(ext_t), intent(in) :: this
    integer, intent(in) :: k
    real, dimension(k) :: r
    integer :: i
    do i = 1, k
       r(i) = real(i) * 4.0
    end do
  end function ext_get_scaled_arr

  function base_get_tag(this) result(s)
    class(base_t), intent(in) :: this
    character(len=6) :: s
    s = "BASE  "
  end function base_get_tag

  function ext_get_tag(this) result(s)
    class(ext_t), intent(in) :: this
    character(len=6) :: s
    s = "EXT   "
  end function ext_get_tag

  function base_get_dyn_tag(this) result(s)
    class(base_t), intent(in) :: this
    character(len=this%n) :: s
    s = "B"
  end function base_get_dyn_tag

  function ext_get_dyn_tag(this) result(s)
    class(ext_t), intent(in) :: this
    character(len=this%n) :: s
    s = "E"
  end function ext_get_dyn_tag

  function pp_arr_impl(k) result(r)
    integer, intent(in) :: k
    real, dimension(k) :: r
    integer :: i
    do i = 1, k
       r(i) = real(i) + 0.5
    end do
  end function pp_arr_impl

  function pp_chr_impl() result(s)
    character(len=4) :: s
    s = "PP4!"
  end function pp_chr_impl

  subroutine check_poly(obj, expect_ext)
    class(base_t), intent(in) :: obj
    logical, intent(in) :: expect_ext
    real, dimension(:), allocatable :: a1, a2, a3
    character(len=6) :: tag
    character(len=obj%n) :: dtag

    allocate(a1(obj%n), source=obj%get_arr())
    allocate(a2(2), source=obj%get_fixed_arr())
    allocate(a3(3), source=obj%get_scaled_arr(3))
    tag = obj%get_tag()
    dtag = obj%get_dyn_tag()

    print *, a1, a2, a3, ":", tag, ":", dtag, ":"

    if (expect_ext) then
       if (any(abs(a1 - [11.0, 12.0, 13.0]) > 1.0e-5)) STOP 1
       if (any(abs(a2 - [2.5, 4.0]) > 1.0e-5)) STOP 2
       if (any(abs(a3 - [4.0, 8.0, 12.0]) > 1.0e-5)) STOP 3
       if (tag /= "EXT   ") STOP 4
       if (len(dtag) /= 3 .or. dtag(1:1) /= "E") STOP 5
    else
       if (any(abs(a1 - [1.0, 2.0]) > 1.0e-5)) STOP 6
       if (any(abs(a2 - [1.0, 2.0]) > 1.0e-5)) STOP 7
       if (any(abs(a3 - [2.0, 4.0, 6.0]) > 1.0e-5)) STOP 8
       if (tag /= "BASE  ") STOP 9
       if (len(dtag) /= 2 .or. dtag(1:1) /= "B") STOP 10
    end if
  end subroutine check_poly

end module gap_aws6_var_m

program gap_dg_allocate_with_source_6_variant
  use gap_aws6_var_m
  implicit none

  type(base_t) :: b
  type(ext_t) :: e
  procedure(arr_iface), pointer :: fp_arr => null()
  procedure(chr_iface), pointer :: fp_chr => null()
  real, dimension(:), allocatable :: pa
  character(len=4) :: pc

  b%n = 2
  e%n = 3

  call check_poly(b, .false.)
  call check_poly(e, .true.)

  fp_arr => pp_arr_impl
  fp_chr => pp_chr_impl
  allocate(pa(2), source=fp_arr(2))
  pc = fp_chr()
  print *, pa, ":", pc, ":"
  if (any(abs(pa - [1.5, 2.5]) > 1.0e-5)) STOP 11
  if (pc /= "PP4!") STOP 12
end program gap_dg_allocate_with_source_6_variant
