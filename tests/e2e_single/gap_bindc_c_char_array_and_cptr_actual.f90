! gap_bindc_c_char_array_and_cptr_actual — at a BIND(C) CALL SITE each Fortran
! actual must be converted to the C declaration's parameter type.  Here the two
! non-VALUE actuals need two different conversions, and one of them is a
! SCALAR pointer:
!
!   * `character(kind=c_char, len=:), allocatable`  → the character buffer,
!     `char*` (a scalar deferred-length CHARACTER, lowered to `fortran_char`,
!     already converts to `const char*`),
!   * `type(c_ptr), intent(inout)` (non-VALUE) → passed BY ADDRESS, so
!     `void**` — which the C prototype spells `char**`.
!
! 判别轴 = 一次 BIND(C) 调用里**标量非 VALUE 哑元**必须按址传(`&endptr`)。
! 生成端把 `endptr`(裸 `void*`)按值送进 C 原型 ⇒ 编不过。语料
! (016-json-fortran, json_string_utilities.F90:300-307, 调用点 :367
! `rval = strtod( c_str, endptr )`)。
!
! Fortran:   PASS (4 配置编译+运行, 打印 PASS)
! alforce:   FAIL (BUILD_FAIL — invalid conversion from 'void*' to 'char**')

module gap_bcac_m
  use, intrinsic :: iso_c_binding, only: c_char, c_double, c_ptr, c_null_ptr, &
                                         c_null_char
  implicit none
contains
  subroutine conv(str, rval)
    character(len=*), intent(in) :: str
    real(c_double), intent(out) :: rval
    type(c_ptr) :: endptr
    character(kind=c_char, len=:), allocatable :: c_str
    interface
       function strtod(s, e) result(d) bind(C, name="strtod")
         import
         implicit none
         character(kind=c_char), dimension(*), intent(in) :: s
         type(c_ptr), intent(inout) :: e
         real(c_double) :: d
       end function strtod
    end interface
    c_str = trim(str) // c_null_char
    endptr = c_null_ptr
    rval = strtod(c_str, endptr)
  end subroutine conv
end module gap_bcac_m

program gap_bindc_c_char_array_and_cptr_actual
  use gap_bcac_m
  use, intrinsic :: iso_c_binding, only: c_double
  implicit none
  real(c_double) :: v
  call conv('3.5', v)
  if (abs(v - 3.5d0) < 1.0d-12) then
     print *, 'PASS'
  else
     print *, 'FAIL'
  end if
end program gap_bindc_c_char_array_and_cptr_actual
