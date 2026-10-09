! gap_generic_array_constructor_actual_variant.f90 — 判别变体
!   来源模式与 gap_generic_array_constructor_actual.f90 同一根因
!   (数组构造器实参的秩在泛型派发里丢失), 但形状专门让「代理修法」失败。
!
! 判别对象: 「把构造器实参当成它【元素】的类型」这一类修法。
!   - 修法 A (代理): 保留 _first_element_type 的元素类型, 只把泛型匹配放宽成
!     「元素身份相同即可」。此时构造器 [1,2,3] 的类型仍是标量 INTEGER,
!     于是它匹配【标量具体】add_scalar —— 同元素类型的标量具体存在, 且排在
!     前面, 派发【静默选错】, 结果错但不报错。
!   - 修法 B (权威): 构造器是【数组】表达式 (F2018 7.5.4.4 / R769),
!     类型 = 元素身份 + 秩, 于是匹配 add_vector (秩 1), 结果正确。
!
! 因此: 只让主案例通过、却没把秩带上的修法, 在本变体上会打印 N=-123456 而不是
! N=6 (exit 1), 判 DIFF —— 本变体专门钉住「秩必须进入实参侧的类型身份」。
!
! 语义权威: 数组与其元素是不同类型 (F2018 15.5.2.4 p2 只排除 POINTER/
!   ALLOCATABLE 属性, 不排除 rank)。
!
! Fortran:   通过 (4 个配置均 exit 0, stdout 打印 N=6 与 PASS, stderr 为空)
! alforce:   通过 (修复后; 修复前该形状静默选中 add_scalar)

module gap_gac_variant_mod
  implicit none
  private
  public :: run

  type, public :: holder
    integer :: n = 0
  contains
    ! NOTE the ORDER: the SCALAR specific is listed first, and it has the SAME
    ! element type (INTEGER) as the array constructor below.  A dispatch that
    ! types the constructor as its element therefore picks THIS one.
    procedure, pass(me) :: add_scalar
    procedure, pass(me) :: add_vector
    generic, public :: add => add_scalar, add_vector
  end type holder

contains

  subroutine add_scalar(me, v)
    class(holder), intent(inout) :: me
    integer, intent(in) :: v
    ! A number no correct dispatch can produce, so a silent misdispatch is
    ! visible in the diff rather than merely plausible.
    me%n = me%n - v * 41152
  end subroutine add_scalar

  subroutine add_vector(me, v)
    class(holder), intent(inout) :: me
    integer, intent(in) :: v(:)
    me%n = me%n + sum(v)
  end subroutine add_vector

  subroutine run()
    type(holder) :: h
    ! Rank-1 array constructor: Fortran selects add_vector (rank 1),
    ! so n = 1 + 2 + 3 = 6.
    call h%add([1, 2, 3])
    print '(A,I0)', 'N=', h%n
    if (h%n == 6) then
      print '(A)', 'PASS'
    else
      print '(A)', 'FAIL'
      stop 1
    end if
  end subroutine run

end module gap_gac_variant_mod

program gap_generic_array_constructor_actual_variant
  use gap_gac_variant_mod
  implicit none
  call run()
end program gap_generic_array_constructor_actual_variant
