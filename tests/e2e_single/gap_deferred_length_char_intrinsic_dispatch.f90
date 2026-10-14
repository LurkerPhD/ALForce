! gap_deferred_length_char_intrinsic_dispatch — a DEFERRED-LENGTH allocatable
! CHARACTER receiver (C++ `f2c::fortran_char`) or a deferred-length CHARACTER
! array (C++ `f2c::fstrs_view`) reaches the runtime with a receiver type the
! intrinsic overload set does not enumerate.
!
! 症状(BUILD_FAIL, 整批全 C++ 的 sweep, build_jsonfortran/f2c_log/baseline.log,
! 2026-10-14 13:27, 59 stem 全 C++ 混合构建, round 21):
!
!   src/json_string_utilities.cpp:645 (源 json_string_utilities.F90:1012,
!     `i = index(str,s1)`, str 是 `character(kind=CK,len=:),allocatable,intent(inout)`)
!       i = f2c::index<f2c_i4>(str, s1);
!     ⇒ error: no matching function for call to
!               'index<f2c_i4>(f2c::fortran_char&, f2c::fstring_view&)'
!       g++ 列出 19 个候选(fstring<N>/fstring_view/std::string/fstring_dyn/
!       common_ref 的各种组合), 没有一个接受 fortran_char 作第一实参。
!
!   src/json_string_utilities.cpp:370 (源 :102, `if (scan(str,"\") > 0)`)
!   src/json_value_module.cpp:8721 (源 :12045, `if (scan(c, json.comment_char) > 0)`)
!       return _scan_n(_sptr(s), _slen(s), _sptr(set), _slen(set), back);
!     ⇒ error: no matching function for call to '_sptr(const f2c::fortran_char&)'
!       (fortran_string.h:2443, 由上面的 scan 实例化带出; 四个候选
!        fstring<N>/std::string/fstring_view/fstring_dyn 都不认 fortran_char)
!
! 根因(语义权威 = 实参在 Fortran 声明里的类型, 不是它在 C++ 里长成的样子):
! `character(len=:),allocatable` 在生成的 C++ 里是多态的仿 Fortran 字符串
! (`f2c::fortran_char`; 数组形态 `f2c::fstrs_view`, 见
! runtime/fortran_string.h:1568), 而 runtime 的**变换类内建**重载集是按
! **类型形状逐个枚举**出来的 —— 同一族里已经修过的两点正是这条轴的另外两个
! 取值, 且各已留下一个独立案例(证明它们与本案例不是同一根因):
!   * f2c::substr/f2c::trim 的 `fstring_view<->std::string` 交叉重载
!     → tests/e2e_single/gap_trim_fstring_view_std_string.f90
!   * f2c::fstring_dyn 的 index 重载
!     → tests/e2e_single/gap_fstring_dyn_index.f90
! 本案例是同一族里**第三、第四个**落到 fortran_char / fstrs_view 上的取值:
! 接收者(或 scan 的集合实参)是 `character(len=:)` 这一种声明。
!
! 判别轴 = **接收者的声明是 deferred-length 的 allocatable CHARACTER**
! (标量 ⇒ fortran_char, 数组 ⇒ fstrs_view), 而不是定长 `fstring<N>`、假定长度
! 哑元 `fstring_view`、或 std::string。本案例把三者并列: 只有 deferred-length
! 的那两行命中, 定长/假定长度的同一次 index 调用编得过(见 probe_index_control)。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! alforce:   FAIL (BUILD_FAIL — no matching function for call to
!                    'index<f2c_i4>(fortran_char&, fstring_view&)' /
!                    '_sptr(const f2c::fortran_char&)')

module gap_dlc_m
  implicit none
contains

  ! 语料 :645 的形状: 接收者是 deferred-length allocatable CHARACTER 哑元
  ! (intent(inout), 与语料 json_string_utilities.F90:1012 逐字同属性),
  ! 第二实参是假定长度 CHARACTER 哑元(C++ fstring_view)
  ! ⇒ index(fortran_char&, fstring_view&), 命中。
  subroutine probe_index(str, s1, col)
    implicit none
    character(len=:),allocatable,intent(inout) :: str
    character(len=*),intent(in)                :: s1
    integer,intent(out)                        :: col

    col = index(str, s1)
  end subroutine probe_index

  ! 对照(不命中): 同一次 index 调用换成定长局部 fstring<N> 与假定长度哑元
  ! fstring_view —— 两者都有重载, 编得过。判别轴不是"第二实参是 fstring_view"。
  subroutine probe_index_control(card, col)
    implicit none
    character(len=*),intent(in) :: card
    character(len=8)            :: fixed          ! ⇒ fstring<8>
    integer,intent(out)         :: col

    fixed = card
    col = index(fixed, 'c')                       ! fstring<8> + const char*: 有重载
    col = col + index(card, 'c')                  ! fstring_view + const char*: 有重载
  end subroutine probe_index_control

  ! 语料 :370 / :12045 的形状: SCAN 的**集合实参**是 deferred-length
  ! allocatable CHARACTER(C++ fortran_char)。scan 经模板
  ! `_sptr(s)/_slen(s)/_sptr(set)/_slen(set)` 实例化, 而 _sptr 的候选集
  ! (fortran_string.h:2403-2406)不认 fortran_char ⇒ 实例化即失败。
  ! 两个落点各一次: 集合是 fortran_char 哑元、集合是 fortran_char 组件(此处
  ! 用哑元代表同一声明种类), 分别对应语料的 scan(str,marker) 与 scan(c,·)。
  subroutine probe_scan(str, marker, flag, n)
    implicit none
    character(len=:),allocatable,intent(inout) :: str
    character(len=:),allocatable,intent(in)    :: marker    ! ⇒ fortran_char
    character(len=:),allocatable,intent(in)    :: flag      ! ⇒ fortran_char
    integer,intent(out)                        :: n
    character(len=1)                           :: c         ! ⇒ fstring<1>

    c = str(1:1)
    n = 0
    if (scan(str, marker) > 0) n = n + 1     ! _sptr(集合) 是 fortran_char
    if (scan(c, flag) > 0)     n = n + 1     ! 同一 _sptr 的第二个实例化
  end subroutine probe_scan

end module gap_dlc_m

program gap_deferred_length_char_intrinsic_dispatch
  use gap_dlc_m
  implicit none

  character(len=:),allocatable :: s
  character(len=:),allocatable :: mark
  character(len=:),allocatable :: hash
  integer :: col, n, nbad

  nbad = 0
  s    = 'abc#def'
  mark = '#'
  hash = '#'

  call probe_index(s, 'c', col)                  ! 语料 :645 的调用形状
  if (col /= 3) nbad = nbad + 1

  call probe_index_control('abc#def', col)       ! 对照: 应编过且正确
  if (col /= 6) nbad = nbad + 1                  ! index=3 + index=3

  call probe_scan(s, mark, hash, n)              ! 语料 :370 / :12045 的调用形状
  if (n /= 1) nbad = nbad + 1                    ! scan('abc#def','#')=4, scan('a','#')=0

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_deferred_length_char_intrinsic_dispatch
