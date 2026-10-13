! gap_internal_write_variable_format — 内部 WRITE 的 FMT= 是**假定长度 CHARACTER
! 哑元**(C++ 里是 `f2c::fstring_view`)时, 生成 `f2c::sprintf(str, int_fmt)`, 而
! `f2c::sprintf` 的格式实参只接受 `const char*` → 无匹配重载编不过。
!
! 语料(016-json-fortran, 整批全 C++ 的 sweep, build_jsonfortran/f2c_log/baseline.log,
! family `no matching function for call to 'sprintf(f2c::fstring_view&, ...)'` 2x):
!   * src/json_string_utilities.F90:102  (integer_to_string)
!         character(kind=CDK,len=*),intent(in) :: int_fmt
!         write(str,fmt=int_fmt,iostat=istat) ival
!   * src/json_string_utilities.F90      (real_to_string, 同型)
!   对应生成的 C++(json_string_utilities.cpp:28 / :77):
!         f2c::sprintf(str, int_fmt), ival;   // int_fmt 是 f2c::fstring_view
!   编译诊断(src/runtime/write.h:5234):
!         candidate 1: sprintf(Target&, const char*)
!           cannot convert 'int_fmt' (type 'f2c::fstring_view') to type 'const char*'
!
! 根因(runtime 重载集按形状不全): `src/runtime/write.h` 里
!   `sprintf(Target&, const char*)` / `sprintf(Target&, size_t, size_t, const char*)`
!   只认 `const char*` 格式; 而假定长度 CHARACTER 哑元的 C++ 表示是非 owning 的
!   `f2c::fstring_view`。同族的 TRIM 有 fstring_view / fortran_char 重载,
!   ADJUSTL 缺(见 gap_adjustl_view_receiver), sprintf 的**格式实参**也缺。
!
! 判别轴 = **格式串的来源类型**。对照(都实测):
!   * 格式是本地定长变量 `character(len=10) :: fmt` → `f2c::fstring<10>`,
!     有对应重载, 编得过;
!   * 格式是**假定长度哑元** → `f2c::fstring_view`, 无重载 → 失败;
!   * 格式是**字面量** `write(str,'(I5)')` → 走别的 sprintf 形态, 编得过。
!   本 fixture 把三种都放进去, 只让哑元那一条触发(坏路径)。
!
! Fortran:   PASS (4 个配置编译+运行, 打印 PASS, stderr 干净)
! alforce:   FAIL (BUILD_FAIL — no matching function for call to
!                              'sprintf(f2c::fstring_view&, f2c::fstring_view&)')

module gap_tostr_m
  implicit none
contains

  subroutine integer_to_string(ival, int_fmt, str)
    integer,intent(in)             :: ival
    character(len=*),intent(in)    :: int_fmt   ! → f2c::fstring_view
    character(len=*),intent(out)   :: str
    integer                        :: istat
    ! FMT= 是假定长度哑元 —— sprintf 无 fstring_view 格式重载
    write(str, fmt=int_fmt, iostat=istat) ival
    if (istat /= 0) str = repeat('*', len(str))
  end subroutine integer_to_string

end module gap_tostr_m

program gap_internal_write_variable_format
  use gap_tostr_m
  implicit none
  character(len=20) :: s
  character(len=10) :: fmt      ! 对照: 本地定长格式变量(有重载, 编得过)
  integer           :: nbad

  nbad = 0

  ! (1) 坏路径: 格式串经假定长度哑元传入
  fmt = '(I5)'
  call integer_to_string(42, fmt, s)
  if (s(1:5) /= '   42') nbad = nbad + 1

  call integer_to_string(-7, '(I4)', s)   ! 实参是字面量, 形参仍是 fstring_view
  if (s(1:4) /= '  -7') nbad = nbad + 1

  ! (2) 对照: 本地定长变量直接作 FMT(不经哑元)
  write(s, fmt=fmt) 123
  if (s(1:5) /= '  123') nbad = nbad + 1

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_internal_write_variable_format
