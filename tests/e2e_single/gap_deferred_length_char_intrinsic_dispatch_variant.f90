! gap_deferred_length_char_intrinsic_dispatch_variant — the DISCRIMINATING
! variant of gap_deferred_length_char_intrinsic_dispatch.
!
! The main case's failing call is ONE signature, and the compiler printed it:
!   index<f2c_i4>(f2c::fortran_char&, f2c::fstring_view&)
! A fix that adds exactly that signature (a hand-written
! ``index(const fortran_char&, const fstring_view&)``) makes the main case
! pass.  That fix is a PROXY: it enumerates one more receiver×needle PAIR,
! when the authority is the operand's SHAPE.  This variant is built so the
! proxy compiles every line of the main case and fails here.
!
! 判别轴 = 同一个"接收者/操作数形状"的集合是否被整体覆盖,而不是被报告的那一个
! 签名。四处只有"形状"变了、声明种类没变:
!   (1) 针(第二实参)本身也是 deferred-length ⇒ fortran_char × fortran_char,
!       不是报告里的 fortran_char × fstring_view。
!   (2) 同一个 deferred-length 接收者上的 BACK=.TRUE.(标准的可选实参)。
!   (3) 零长度针: INDEX 自身的结果规则(结果为 1)必须在任何路由下都成立。
!   (4) 接收者是假定长度哑元(fstring_view)、针是 deferred-length
!       (fortran_char) —— 与 (1) 相反的方向,同样是合法 Fortran。
!   (5) SCAN: 接收者是 deferred-length、集合是字面量('b');以及两个操作数
!       都是 deferred-length 且 BACK=.TRUE.。
!
! 对照(与主案例同一风格,证明轴不是"凡 deferred-length 就错"):
!   * 定长局部 fstring<8> 与假定长度哑元 fstring_view 作接收者、针是字面量
!     —— 重载集里本来就有,任何版本都编得过。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS) —— 语义已用 gfortran 数字钉住
!            (见每处断言后的期望值)。
! alforce(修复后): PASS。修复前: BUILD_FAIL(与主案例同一批候选缺失)。

module gap_dlc_variant_m
  implicit none
contains

  ! (1) 针也是 deferred-length allocatable ⇒ fortran_char × fortran_char。
  !     代理修法(只加 fortran_char × fstring_view)在这里编不过。
  integer function probe_ff(hay, needle)
    implicit none
    character(len=:),allocatable,intent(in) :: hay
    character(len=:),allocatable,intent(in) :: needle
    probe_ff = index(hay, needle)
  end function probe_ff

  ! (2) 同一个接收者形状上的 BACK=.TRUE. —— 可选实参必须跟着走。
  integer function probe_ff_back(hay, needle)
    implicit none
    character(len=:),allocatable,intent(in) :: hay
    character(len=:),allocatable,intent(in) :: needle
    probe_ff_back = index(hay, needle, back=.true.)
  end function probe_ff_back

  ! (3) 零长度针 —— INDEX 的返回值规则(1),不是"没找到"(0)。
  integer function probe_ff_empty(hay, needle)
    implicit none
    character(len=:),allocatable,intent(in) :: hay
    character(len=:),allocatable,intent(in) :: needle
    probe_ff_empty = index(hay, needle)
  end function probe_ff_empty

  ! (4) 反方向: 假定长度哑元(fstring_view)接收、deferred-length 针。
  integer function probe_vf(hay, needle)
    implicit none
    character(len=*),intent(in)            :: hay
    character(len=:),allocatable,intent(in) :: needle
    probe_vf = index(hay, needle)
  end function probe_vf

  ! (5a) SCAN: deferred-length 接收者 + 字面量集合。
  integer function probe_scan_lit(hay)
    implicit none
    character(len=:),allocatable,intent(in) :: hay
    probe_scan_lit = scan(hay, 'b')
  end function probe_scan_lit

  ! (5b) SCAN: 两个操作数都 deferred-length,且 BACK=.TRUE.。
  integer function probe_scan_back(hay, set)
    implicit none
    character(len=:),allocatable,intent(in) :: hay
    character(len=:),allocatable,intent(in) :: set
    probe_scan_back = scan(hay, set, back=.true.)
  end function probe_scan_back

  ! 对照: 接收者不是 deferred-length(定长局部 / 假定长度哑元),针是字面量。
  integer function probe_control(card)
    implicit none
    character(len=*),intent(in) :: card
    character(len=8)            :: fixed
    fixed = card
    probe_control = index(fixed, 'c') + index(card, 'c') + scan(card, 'd')
  end function probe_control

end module gap_dlc_variant_m

program gap_deferred_length_char_intrinsic_dispatch_variant
  use gap_dlc_variant_m
  implicit none

  character(len=:),allocatable :: hay
  character(len=:),allocatable :: hash
  character(len=:),allocatable :: two
  character(len=:),allocatable :: empty
  integer :: nbad

  nbad = 0
  hay   = 'ab#cd#ef'
  hash  = '#'
  two   = '#c'
  empty = ''

  ! (1) 3 = 第一次出现的位置
  if (probe_ff(hay, hash) /= 3) nbad = nbad + 1
  ! 针是两字符的 deferred-length ⇒ 3 ('#c')
  if (probe_ff(hay, two) /= 3) nbad = nbad + 1

  ! (2) 6 = 最后一次出现的位置
  if (probe_ff_back(hay, hash) /= 6) nbad = nbad + 1

  ! (3) 零长度针 ⇒ 1
  if (probe_ff_empty(hay, empty) /= 1) nbad = nbad + 1

  ! (4) 假定长度哑元接收 + deferred-length 针 ⇒ 3
  if (probe_vf(hay, hash) /= 3) nbad = nbad + 1

  ! (5a) 'ab#cd#ef' 里 'b' 在 2
  if (probe_scan_lit(hay) /= 2) nbad = nbad + 1
  ! (5b) 反向扫描 '#' ⇒ 6
  if (probe_scan_back(hay, hash) /= 6) nbad = nbad + 1

  ! 对照: 'abcd#ef' 定长/假定长度接收者
  !   index(fixed,'c')=3 + index(card,'c')=3 + scan(card,'d')=4 ⇒ 10
  if (probe_control('abcd#ef') /= 10) nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_deferred_length_char_intrinsic_dispatch_variant
