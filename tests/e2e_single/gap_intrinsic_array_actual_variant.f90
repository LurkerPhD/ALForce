! gap_intrinsic_array_actual_variant.f90
!
! 判别变体 (discriminating variant) of gap_intrinsic_array_actual.f90.
!
! 基线把判别实参放在数组族的两个成员上: SIZE (array inquiry -> INTEGER 标量)
! 与 RESHAPE (array transform -> 数组)。一个"在 ExprTypeResolutionPass 里把
! SIZE 与 RESHAPE 两个名字写死"的代理修法能通过基线 —— 因为基线的判别实参只
! 落在它们身上。本变体改用【同一族的另外两个成员】:
!
!   COUNT(MASK [,DIM][,KIND]) -> INTEGER 标量   (F2018 16.9.53, array inquiry)
!   PACK(ARRAY, MASK [,VECTOR]) -> 与 ARRAY 同型数组 (F2018 16.9.134,
!                                                     array transform)
!
! 该代理修法必然失败 (COUNT / PACK 呼叫点仍留 cpp_type=None -> H008), 而读取
! 族的权威表 (`src/intrinsics.py`) 的修法则通过。
!
! 语义权威: 内建的结果类型由标准按【族的身份】固定, 与运行期无关 ——
!   COUNT(MASK) -> INTEGER 标量 (F2018 16.9.53);
!   PACK(ARRAY, MASK) -> 与 ARRAY 同类型同种别的数组 (F2018 16.9.134)。
! 与基线用到的 SIZE (16.9.163) / RESHAPE (16.9.163) 是同一条规则的两支, 而
! 基线的判别实参只覆盖其中两支 ⇒ 只锁一个"名单"的修法在族内另两支上失败。
!
! 第二个判别实参是【带条件的数组变换】(PACK 而非 RESHAPE): 结果仍是数组,
! 但它的 SHAPE 由 MASK 在运行期决定 —— 这检验的是"结果类型按族固定"这条规则,
! 而不是某个内建的名字。
!
! Fortran:   通过 (gfortran: N=9, PASS, exit 0)
! alforce:   失败 (error[H008]: unit 'RUN' contains an untyped expression
!                   (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None)

module gap_intrinsic_array_actual_variant_mod
  implicit none
  private
  public :: run

  type, public :: holder
     integer :: n = 0    !! accumulator, so the run is observable
   contains
     procedure, pass(me) :: put_scalar   !! discriminator: INTEGER scalar
     procedure, pass(me) :: put_array    !! discriminator: INTEGER array
     generic, public :: put => put_scalar, put_array
  end type holder

contains

  subroutine put_scalar(me, v)
    class(holder), intent(inout) :: me
    integer, intent(in) :: v
    me%n = me%n + v
  end subroutine put_scalar

  subroutine put_array(me, v)
    class(holder), intent(inout) :: me
    integer, dimension(:), intent(in) :: v
    me%n = me%n + sum(v)
  end subroutine put_array

  subroutine run()
    type(holder) :: h
    integer :: arr(4)

    arr = [1, 2, 3, 4]

    ! COUNT -> INTEGER scalar, so the generic must select put_scalar.
    call h%put(count(arr > 2))

    ! PACK -> INTEGER array, so the generic must select put_array.
    call h%put(pack(arr, arr > 2))

    print '(A,I0)', 'N=', h%n
    if (h%n == 2 + 7) then
      print '(A)', 'PASS'
    else
      print '(A)', 'FAIL'
      stop 1
    end if
  end subroutine run

end module gap_intrinsic_array_actual_variant_mod

program gap_intrinsic_array_actual_variant
  use gap_intrinsic_array_actual_variant_mod
  implicit none
  call run()
end program gap_intrinsic_array_actual_variant
