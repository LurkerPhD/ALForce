! gap_intrinsic_array_actual_rank2_variant.f90
!
! 判别变体 (discriminating variant) of gap_intrinsic_array_actual.f90.
!
! 基线把判别实参放在【结果与实参同秩】的数组族成员上 (SIZE -> 标量,
! RESHAPE -> 数组), 一个"在 ExprTypeResolutionPass 里把 SIZE 与 RESHAPE
! 两个名字写死"的代理修法能通过基线。本变体改用【会改变秩】的族成员:
!
!   TRANSPOSE(MATRIX) -> 与 MATRIX 同类型同种别、秩为 2 的数组 (F2018 16.9.194)
!
! 并用它作为一个 GENERIC type-bound 引用的判别实参 —— 该引用按实参的
! 【类型(含秩)】派发具体过程 (F2018 15.5.2.4):
!   put_vec 收 integer, dimension(:)   (秩 1)
!   put_mat 收 integer, dimension(:,:) (秩 2)
! TRANSPOSE 的结果是秩 2 ⇒ 必须选中 put_mat。
!
! 该代理修法必然失败 (TRANSPOSE 呼叫点仍留 cpp_type=None -> H008), 而读取族
! 权威表 (src/intrinsics.py 的 ARRAY_TRANSFORM_INTRINSICS) 的修法则通过。
!
! 本变体另外钉住"结果秩"这一位: 只把族名写进表、却不给出族的【结果秩规则】
! 的修法, 会在 TRANSPOSE 上答不出秩 (或答成 1), 于是 rank-2 的
! put_mat 匹配不上 —— H008 或派发到 put_vec。
!
! 语义权威: 内建的结果类型由标准按【族的身份】固定, 与运行期无关 ——
!   TRANSPOSE(MATRIX) -> 与 MATRIX 同型、秩 2 的数组;
!   它与基线用到的 SIZE / RESHAPE 是同一条规则的不同支, 而基线的判别实参
!   只覆盖"结果秩与实参相同"的那两支 ⇒ 只锁一个"名单"、或只锁"秩不变"的
!   修法, 在本变体上失败。
!
! Fortran:   通过 (gfortran: N=21000, PASS, exit 0)
! alforce:   失败 (error[H008]: unit 'RUN' contains an untyped expression
!                   (HirMemberAccess): ExprTypeResolutionPass left cpp_type=None)

module gap_intrinsic_array_actual_rank2_variant_mod
  implicit none
  private
  public :: run

  type, public :: holder
     integer :: n = 0    !! accumulator, so the run is observable
  contains
     procedure, pass(me) :: put_vec   !! discriminator: rank-1 array
     procedure, pass(me) :: put_mat   !! discriminator: rank-2 array
     generic, public :: put => put_vec, put_mat
  end type holder

contains

  subroutine put_vec(me, v)
    class(holder), intent(inout) :: me
    integer, dimension(:), intent(in) :: v
    me%n = me%n + sum(v)
  end subroutine put_vec

  subroutine put_mat(me, v)
    class(holder), intent(inout) :: me
    integer, dimension(:,:), intent(in) :: v
    ! Scaled so a rank-1 dispatch is distinguishable from the correct one.
    me%n = me%n + 1000 * sum(v)
  end subroutine put_mat

  subroutine run()
    type(holder) :: h
    integer :: src(6), m(3,2)

    src = [1, 2, 3, 4, 5, 6]
    m = reshape(src, [3, 2])

    ! TRANSPOSE -> rank-2 array, so the generic must select put_mat.
    call h%put(transpose(m))

    print '(A,I0)', 'N=', h%n
    if (h%n == 1000 * 21) then
      print '(A)', 'PASS'
    else
      print '(A)', 'FAIL'
      stop 1
    end if
  end subroutine run

end module gap_intrinsic_array_actual_rank2_variant_mod

program gap_intrinsic_array_actual_rank2_variant
  use gap_intrinsic_array_actual_rank2_variant_mod
  implicit none
  call run()
end program gap_intrinsic_array_actual_rank2_variant
