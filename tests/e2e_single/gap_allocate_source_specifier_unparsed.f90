! gap_allocate_source_specifier_unparsed.f90
!   ALLOCATE 的 `SOURCE=` / `MOLD=` 说明符（F2018 9.7.1.2）被当成了一个
!   "分配对象"，alforce 生成的 C++ 于是把关键字本身当成名字：
!
!       f2c_r4 source = {0};          <-- 关键字被当标量声明出来
!       source.resize();              <-- 再按可分配对象用法引用它
!       f2c_r4 to%dbl_value = {0};    <-- 关键字被当分配对象名的"基名"
!
!   g++ 报（与语料 baseline 逐字同形）：
!       ‘source’ was not declared in this scope      （语料里顶层无该名时的表现）
!       request for member ‘resize’ in ‘source’,
!           which is of non-class type ‘f2c_r4’      （本案例的表现）
!       expected initializer before ‘%’ token
!
! 来源: benchmark/016-json-fortran/json-fortran/
!   src/json_value_module.F90:1484
!       if (allocated(from%dbl_value)) allocate(to%dbl_value,source=from%dbl_value)
!   src/json_value_module.F90:1485   (log_value, 同形)
!   src/json_value_module.F90:1487   (int_value, 同形)
!   src/json_value_module.F90:1587-1590
!       if (allocated(c%from%dbl_value)) allocate(new%dbl_value,source=c%from%dbl_value)
!   （第二个生产形态：分配对象是 `rec%from%dbl_value` 这样的成员链）
!
!   全语料只有这 6 处带说明符的 ALLOCATE（在 src 目录下 grep "source *="），
!   形态完全相同；`mold=` 在该语料中不存在，故不造兄弟。
!
! 生产周期: sweep round 8（build_jsonfortran baseline，59 stem 全 C++ 混合构建）
!   失败: BUILD_FAIL — 6 TU FAILED / 149 error
!     src/json_value_module.cpp:409/413/420/491/495/502  ‘source’ was not declared
!   归因: 【不是】reconvert 回归，也【不是】跨编译器浮点噪声 —— 这是编译期
!   BUILD_FAIL，baseline 里没有任何 benchmark DIFF。
!
! 判别轴（本案例两侧都放）：
!   * 分配对象是【裸名成员】`to%dbl_value`（site 1，1484）
!   * 分配对象是【成员链】`rec%from%dbl_value`（site 2，1587）
!   前者是"关键字被当分配对象名"，后者是"关键字遮住了 `%member` 链的基名"；
!   只按其一取形状的补丁会在另一侧当场失败。
!
! 合法说明符只影响初始化值，本案例的自检把每个 `source=` 目标与源值逐一比对，
! 因此"(a) 关键字被误解析"与"(b) 值没被复制"两种错误都能被这一点抓到。
module gsrc_mod
  implicit none

  type :: json_value
     integer :: var_type = 0
     real, allocatable    :: dbl_value
     logical, allocatable :: log_value
  end type json_value

  type :: clone_frame
     type(json_value), pointer :: from => null()
  end type clone_frame

contains

  subroutine clone_values(from, to)
    type(json_value), pointer :: from
    type(json_value), pointer :: to
    allocate(to)
    if (allocated(from%dbl_value)) allocate(to%dbl_value, source=from%dbl_value)
    if (allocated(from%log_value)) allocate(to%log_value, source=from%log_value)
    to%var_type = from%var_type
  end subroutine clone_values

  subroutine clone_via_frame(rec, clone_out)
    type(clone_frame), intent(in) :: rec
    type(json_value), pointer :: clone_out
    allocate(clone_out)
    if (allocated(rec%from%dbl_value)) &
       allocate(clone_out%dbl_value, source=rec%from%dbl_value)
    clone_out%var_type = rec%from%var_type
  end subroutine clone_via_frame

end module gsrc_mod

program gap_allocate_source_specifier_unparsed
  use gsrc_mod
  implicit none

  type(json_value), pointer :: src, dst, dst2
  type(clone_frame) :: frame
  real    :: dv
  integer :: iv, nfail
  logical :: lv

  nfail = 0

  allocate(src)
  src%var_type = 7
  allocate(src%dbl_value)
  src%dbl_value = 2.5
  allocate(src%log_value)
  src%log_value = .true.
  frame%from => src

  call clone_values(src, dst)
  call clone_via_frame(frame, dst2)

  if (.not. allocated(dst%dbl_value)) then
     print *, 'FAIL: dst%dbl_value not allocated'
     nfail = nfail + 1
  else
     dv = dst%dbl_value
     if (abs(dv - 2.5) > 1.0e-6) then
        print *, 'FAIL: dst%dbl_value =', dv
        nfail = nfail + 1
     end if
  end if

  if (.not. allocated(dst%log_value)) then
     print *, 'FAIL: dst%log_value not allocated'
     nfail = nfail + 1
  else
     lv = dst%log_value
     if (.not. lv) then
        print *, 'FAIL: dst%log_value =', lv
        nfail = nfail + 1
     end if
  end if

  iv = dst%var_type
  if (iv /= 7) then
     print *, 'FAIL: dst%var_type =', iv
     nfail = nfail + 1
  end if

  if (.not. allocated(dst2%dbl_value)) then
     print *, 'FAIL: dst2%dbl_value not allocated'
     nfail = nfail + 1
  else
     dv = dst2%dbl_value
     if (abs(dv - 2.5) > 1.0e-6) then
        print *, 'FAIL: dst2%dbl_value =', dv
        nfail = nfail + 1
     end if
  end if

  if (nfail == 0) then
     print *, 'SELF-CHECK PASS'
  else
     print *, 'SELF-CHECK FAIL:', nfail
  end if
end program gap_allocate_source_specifier_unparsed
