! gap_c_binding_proc_result_width — BIND(C) 接口过程的**返回类型**取自结果变量
! (`RESULT(r)`) 在接口体里的声明, 而不是该过程**名字的首字母隐式类型**。
!
! 语料(016-json-fortran, json-fortran/src/json_string_utilities.F90:291-318):
!     interface
!        function strtod( str, endptr ) result(d) bind(C, name="strtod" )
!           ...
!           real(c_double) :: d
!        end function strtod
!     end interface
!   `RESULT(d)` 出现在参数表与 `BIND(C,...)` 之间, 于是整个过程头**解析失败**:
!   BIND 没被识别 ⇒ 该过程既不注册进 `bind_c_interface_names`, 也拿不到结果类型;
!   调用点遂按名字首字母隐式定型(`strtod` → REAL → `f2c_r4`)并走 Fortran ABI 包装
!       f2c_r4 F2C_ABI_PROC(strtod)(void*);      // 无定义
!   ⇒ 链接失败。`real(c_double)` 的结果(`f2c_r8`)被丢掉。
!
! 判别轴 = **接口过程的真实返回类型 ≠ 由名字首字母隐式推出的类型**, 且结果变量由
! `RESULT(name)` 命名(`name` ≠ 过程名)。此时声明端与调用端都必须读接口体里那份
! `TYPE(KIND) :: name` 声明 —— 名字隐式定型(ch 首字母 c ⇒ REAL)是错的代理。
! 本案例的结果类型 `integer(c_long)`(8 字节)与首字母隐式 `REAL`(f2c_r4) 宽度不同,
! 且 `labs` 是 <stdlib.h> 的真实 C 符号, 因此声明与调用点必须都落到 `f2c_i8 labs(...)`。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! alforce:   FAIL (BUILD_FAIL — undefined reference to `c_labs_`;
!                      合成的 f2c_r4 F2C_ABI_PROC(c_labs)(void*) 无定义)

module gap_cbw_m
  use, intrinsic :: iso_c_binding, only: c_long
  implicit none
  interface
     function c_labs(v) result(r) bind(c, name="labs")
       import :: c_long
       integer(c_long), value :: v
       integer(c_long) :: r
     end function c_labs
  end interface
contains
  subroutine probe(x, want, nbad)
    integer(c_long), intent(in) :: x, want
    integer, intent(out) :: nbad
    integer(c_long) :: y
    y = c_labs(x)
    nbad = 0
    if (y /= want) nbad = nbad + 1
  end subroutine probe
end module gap_cbw_m

program gap_c_binding_proc_result_width
  use gap_cbw_m
  use, intrinsic :: iso_c_binding, only: c_long
  implicit none
  integer(c_long) :: v, w
  integer :: nbad
  v = -42_c_long
  w = 42_c_long
  call probe(v, w, nbad)
  if (nbad == 0) then
     print *, 'PASS'
  else
     print *, 'FAIL', nbad
  end if
end program gap_c_binding_proc_result_width
