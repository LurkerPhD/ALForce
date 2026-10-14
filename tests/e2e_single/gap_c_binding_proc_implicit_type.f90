! gap_c_binding_proc_implicit_type — 只经 interface / 内在模块(ISO_C_BINDING)可见的
! **外部过程**, 在转换单元内**没有定义**时, 被当成"名字隐式类型"的裸外部函数,
! 合成了一个**隐式类型**的 extern 声明, 而不是用它的真实签名 ⇒ 返回类型丢成
! `f2c_r4`(首字母 `c` ⇒ 默认 REAL)、形参一律降成 `void*` 且个数按调用点默认,
! 调用点遂与声明不符, 编不过。
!
! 语料(016-json-fortran, 整批全 C++ 的 sweep, build_jsonfortran/f2c_log/baseline.log,
! 2026-10-14 07:51, 59 stem 全 C++ 混合构建, round 20):
!   * src/json_string_utilities.F90:329  `str_start = c_loc(c_str)`
!     (:288 声明 `type(c_ptr) :: str_start`) —— 生成的 C++
!         json_string_utilities.cpp:142
!         str_start = F2C_ABI_PROC(c_loc)(f2c_arg(c_str.data()),
!                                         reinterpret_cast<void*>(c_str.size()));
!     而 json_string_utilities.h:31 合成的是
!         f2c_r4 F2C_ABI_PROC(c_loc)(void*, void*);
!     ⇒ `error: cannot convert 'f2c_r4' {aka 'float'} to 'void*' in assignment`
!       (另一个面: 形参个数被默认成 2 —— 真实 `c_loc` 只有 1 个实参)。
!   * src/json_string_utilities.F90:341/355/369
!         `if (c_associated(endptr) .and. .not. c_associated(endptr, str_start))`
!     ⇒ `error: too few arguments to function 'f2c_r4 c_associated_(void*, void*)'`
!       (1 实参的调用撞上默认成 2 形参的合成声明; json_string_utilities.h:30)。
!
! 根因(声明端权威): `c_loc` / `c_associated` 是 ISO_C_BINDING 的**过程实体**,
! 它们既没有本单元的 HIR 定义, 也没有从 `iso_c_binding` 源里读来的签名
! (内在模块没有 Fortran 源)。`src/passes/forward_decls.py` 在"调用目标在整个转换集里
! 找不到定义"时合成的 extern 前向声明走 `_resolve_ret` → `_resolve_ret_type`(约
! `src/passes/forward_decls.py:565-576`, 调用点 :185), 拿不到 HirSymbol 就**退回隐式
! 类型**: `c_loc`/`c_associated` 首字母 `c` ⇒ 默认 REAL ⇒ `f2c_r4`; 形参没有真实信息
! ⇒ 一律 `void*`, 个数按调用点默认。`src/intrinsics.py` 是 Fortran→C++ 映射的唯一权威,
! 它的注释自称 "C_FUNLOC/C_LOC are lowered structurally (address-of), C_SIZEOF via the
! argument type", 但代码里**并不存在**这条结构降级(全 `src/` grep `c_loc` 无命中),
! 也未把 C_LOC/C_ASSOCIATED 注册进 `FORTRAN_INTRINSIC_TO_C`; 于是它们落进隐式类型回退。
!
! 判别轴 = **过程只经 interface / 内在模块可见(整个转换单元内没有它的定义)**, 且它的
! 真实签名不是"默认 REAL + 形参全 `void*`"。同族第二个面(本案例未收, 供修复者参考):
! 用户自己写的 interface 块里 `function mycfun(...) result(p); type(c_ptr) :: p`
! 同样被合成成 `f2c_i4`(首字母 `m` ⇒ 隐式 INTEGER) —— `bind(C)` 与非 `bind(C)` 都一样,
! 语料里 `strtof/strtod/strtold` 的 interface( json_string_utilities.F90:291-318 )亦然,
! 只是它们的首字母恰好推出 REAL 而侥幸通过。任何只按名字特判 `c_loc`/`c_associated`
! 的代理修复, 都过不了这条轴。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS, stderr 干净)
! alforce:   FAIL (BUILD_FAIL — cannot convert 'f2c_r4' to 'void*' in assignment /
!                              too few arguments to function
!                              'f2c_r4 c_associated_(void*, void*)')

module gap_cb_m
  use, intrinsic :: iso_c_binding, only: c_ptr, c_loc, c_associated, &
                                         c_null_ptr, c_char
  implicit none
contains

  subroutine probe(str, nbad)
    character(kind=c_char,len=*), intent(in) :: str
    integer, intent(out)                       :: nbad
    character(kind=c_char,len=:), allocatable, target :: cstr
    type(c_ptr) :: start, endptr

    nbad = 0

    cstr = str
    start = c_loc(cstr)          ! 坏路径: c_loc 无可见定义 ⇒ 合成的 f2c_r4(void*,void*)
    endptr = c_null_ptr

    ! 坏路径: 1 实参的 c_associated 撞上默认 2 形参的合成声明
    if (.not. c_associated(start))               nbad = nbad + 1
    if (.not. c_associated(start, start))        nbad = nbad + 1
    if (c_associated(endptr))                    nbad = nbad + 1
    if (c_associated(start, endptr))             nbad = nbad + 1

    if (len(cstr) /= len(str))                   nbad = nbad + 1
  end subroutine probe

end module gap_cb_m

program gap_c_binding_proc_implicit_type
  use gap_cb_m
  implicit none
  integer :: nbad

  call probe("hello", nbad)

  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_c_binding_proc_implicit_type
