! gap_generic_array_constructor_actual_idorank_variant.f90 — 判别变体 2
!   同 gap_generic_array_constructor_actual 的根因 (数组实参的秩),
!   但钉住【ac-implied-do 贡献的秩】这一半: 见下。
!
! 判别对象: 「把 ac-implied-do 当成一个数组值」的修法。
!   一个 ac-value 贡献的秩 = 它所代表的【那些值】的秩 (F2018 R769 + C7110):
!     - 标量                       -> 0
!     - 嵌套数组构造器 [[1,2],[3,4]] -> 1 (它本身就是一个数组值) ⇒ 外层秩 2
!     - ac-implied-do (/ (i*i,i=1,3) /) -> 0: 它不是值, 而是它所产生的一串值,
!       所以看【body】元素的秩。把它当成"秩 1 的数组值", 外层构造器就变成秩 2。
!
!   本变体里 impl-implied-do 的 body 是标量, 所以构造器是【秩 1】的数组。
!   误判成秩 2 的修法会去匹配 add_matrix (或落到无法构造的秩 2 描述符上),
!   结果既非 N=14 也非可编译 —— 本变体专门钉住这一半。
!
! 语义权威: 数组构造器的秩由 ac-value 的秩决定 (F2018 7.5.4.4 / R769,
!   C7110), 而 ac-implied-do 的 rank 来自其 body (R771 的 ac-value 序列)。
!
! Fortran:   通过 (4 个配置均 exit 0, stdout 打印 N=14 与 PASS, stderr 为空)
! alforce:   通过 (修复后; 秩被灌水的版本会选错具体过程/无法编译)

module gap_gac_idorank_mod
  implicit none
  private
  public :: run

  type, public :: holder
    integer :: n = 0
  contains
    procedure, pass(me) :: add_vector
    procedure, pass(me) :: add_matrix
    generic, public :: add => add_vector, add_matrix
  end type holder

contains

  subroutine add_vector(me, v)
    class(holder), intent(inout) :: me
    integer, intent(in) :: v(:)
    me%n = me%n + sum(v)
  end subroutine add_vector

  subroutine add_matrix(me, v)
    class(holder), intent(inout) :: me
    integer, intent(in) :: v(:,:)
    ! A number no correct dispatch can produce.
    me%n = me%n - sum(v) * 41152
  end subroutine add_matrix

  subroutine run()
    type(holder) :: h
    integer :: i
    ! Implied-DO constructor: its body is SCALAR, so the constructor is a
    ! rank-1 array -> add_vector -> n = 1 + 4 + 9 = 14.
    call h%add((/ (i*i, i=1,3) /))
    print '(A,I0)', 'N=', h%n
    if (h%n == 14) then
      print '(A)', 'PASS'
    else
      print '(A)', 'FAIL'
      stop 1
    end if
  end subroutine run

end module gap_gac_idorank_mod

program gap_generic_array_constructor_actual_idorank_variant
  use gap_gac_idorank_mod
  implicit none
  call run()
end program gap_generic_array_constructor_actual_idorank_variant
