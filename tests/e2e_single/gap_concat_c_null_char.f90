! gap_concat_c_null_char.f90
! Source: benchmark/029-netcdf-fortran/netcdf-fortran/fortran/nf_genatt.F90
!   (calls addCNullChar from fortran/module_netcdf_nc_interfaces.F90:2598,
!    and NC_FILL_CHAR = C_NULL_CHAR in fortran/module_netcdf_nc_data.F90:213)
! Root cause:
!   1) src/alforce/lowering/bound_expr.py lowers str-typed constant_value
!      (such as C_NULL_CHAR and CHARACTER PARAMETERs containing '\0') to a
!      bare CppStringLiteral instead of two-argument std::string("\000", 1).
!   2) src/alforce/cpp_ir/transform.py (constant_fold_string_concat) wraps
!      string literals in single-arg std::string(lit), which truncates at
!      strlen == 0 for "\000" and drops embedded NUL + trailing bytes.
! Fortran:   PASS (all 4 configs: gfortran/ifort x i4/i8)
! alforce:   FAIL (DIFF: C_NULL_CHAR dropped during // concatenation)

module gap_concat_c_null_char_m
  use, intrinsic :: iso_c_binding, only: c_char, c_null_char
  implicit none
contains
  function add_c_null_char(str, nlen) result(cstr)
    character(len=*), intent(in) :: str
    integer, intent(inout) :: nlen
    character(len=(len(str)+1)) :: cstr
    integer :: inull

    nlen = len_trim(str)
    inull = scan(str, c_null_char)
    cstr = repeat(' ', len(cstr))
    if (inull > 0) then
      nlen = inull
      cstr = str(1:nlen)
    else
      cstr = str(1:nlen) // c_null_char
      nlen = nlen + 1
    end if
  end function add_c_null_char

  subroutine check_attr_name(name, ie, out_cstr)
    character(len=*), intent(in) :: name
    integer, intent(out) :: ie
    character(len=*), intent(out) :: out_cstr
    character(len=(len(name)+1)) :: cname

    cname = add_c_null_char(name, ie)
    out_cstr = cname
  end subroutine check_attr_name
end module gap_concat_c_null_char_m

program gap_concat_c_null_char
  use, intrinsic :: iso_c_binding, only: c_char, c_null_char
  use gap_concat_c_null_char_m
  implicit none

  character(kind=c_char), parameter :: fill_char = c_null_char
  character(len=3), parameter :: embedded_nul = 'A' // c_null_char // 'B'

  character(len=11) :: cname1
  character(len=4) :: cname4
  character(len=6) :: word
  character(len=10) :: s1, s2, s3, s4
  integer :: ie1, ie4, len_r, len_l
  logical :: ok1, ok2, ok3, ok4

  ! CASE 1: addCNullChar + nf_genatt pattern
  call check_attr_name('units     ', ie1, cname1)
  ok1 = (ie1 == 6) .and. (cname1(1:5) == 'units') .and. &
        (ichar(cname1(6:6)) == 0) .and. (scan(cname1, c_null_char) == 6)

  ! CASE 2: LHS, middle concatenation, and LEN()
  word = 'abc   '
  s1 = c_null_char // trim(word)
  s2 = trim(word) // c_null_char // 'Z'
  len_r = len(trim(word) // c_null_char)
  len_l = len(c_null_char // trim(word))
  ok2 = (ichar(s1(1:1)) == 0) .and. (s1(2:4) == 'abc') .and. &
        (s2(1:3) == 'abc') .and. (ichar(s2(4:4)) == 0) .and. &
        (s2(5:5) == 'Z') .and. (len_r == 4) .and. (len_l == 4)

  ! CASE 3: CHARACTER PARAMETER alias and embedded NUL constant
  s3 = trim(word) // fill_char
  s4 = trim(word) // embedded_nul
  ok3 = (ichar(s3(4:4)) == 0) .and. (scan(s3, c_null_char) == 4) .and. &
        (s4(1:4) == 'abcA') .and. (ichar(s4(5:5)) == 0) .and. (s4(6:6) == 'B')

  ! CASE 4: empty trimmed string '' // C_NULL_CHAR
  call check_attr_name('   ', ie4, cname4)
  ok4 = (ie4 == 1) .and. (ichar(cname4(1:1)) == 0)

  if (ok1) then
    print *, 'CASE1 PASS'
  else
    print *, 'CASE1 FAIL', ie1, ichar(cname1(6:6)), scan(cname1, c_null_char)
  end if

  if (ok2) then
    print *, 'CASE2 PASS'
  else
    print *, 'CASE2 FAIL', ichar(s1(1:1)), ichar(s2(4:4)), len_r, len_l
  end if

  if (ok3) then
    print *, 'CASE3 PASS'
  else
    print *, 'CASE3 FAIL', ichar(s3(4:4)), scan(s3, c_null_char), ichar(s4(5:5)), s4(6:6)
  end if

  if (ok4) then
    print *, 'CASE4 PASS'
  else
    print *, 'CASE4 FAIL', ie4, ichar(cname4(1:1))
  end if

  if (ok1 .and. ok2 .and. ok3 .and. ok4) then
    print *, 'PASS'
  else
    print *, 'FAIL'
  end if
end program gap_concat_c_null_char
