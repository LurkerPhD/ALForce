! gap_fstrs_view_section_scalar — passing a rank-1 column slice array(:, ii)
! of a rank-2 assumed-shape CHARACTER dummy (lowered to f2c::fstrs_view) fails
! to compile because fstrs_view has no operator()(all_bound, int) overload.
!
! Source: build_dftbplus/f2c_log/baseline.log (035-dftbplus [191/373])
!   * benchmark/035-dftbplus/dftbplus/src/dftbp/io/intrinsicpr.F90:360-380
!     (subroutine printArrayCharR2 calling printContent -> printArrayCharR1):
!       character(lc), intent(in) :: array(:, :)
!       do ii = lbound(array, 2), ubound(array, 2)
!         call printContent(output, array(:, ii), .true.)
!       end do
!   * Generated build_dftbplus/curr/cpp_candidates/src/dftbp/io/intrinsicpr.cpp:261-262:
!       auto _f2c_arg_1_value = array(f2c::sec::all, ii);
!       auto _f2c_arg_1_char_value = f2c::char_array_pack(_f2c_arg_1_value,
!           {static_cast<ptrdiff_t>(f2c::elem_extent_of(_f2c_arg_1_value, 0))}, ...);
!   * g++ errors:
!       runtime/fortran_string.h:1694:27: error: invalid 'static_cast' from type
!         'f2c::all_bound' to type 'ptrdiff_t' {aka 'long int'}
!       runtime/f2c_class_desc.h:2253:19: error: 'const class f2c::fstring_view'
!         has no member named 'extent'
!
! Root cause: f2c::fstrs_view (src/alforce/runtime/fortran_string.h:1689-1865)
!   only defines operator()(all_bound) for rank-1 and
!   operator()(initializer_list<int>, initializer_list<int>) for rank-2.
!   Calling array(f2c::sec::all, ii) falls through to the variadic scalar
!   template operator()(I... idx) returning fstring_view, which fails to
!   static_cast f2c::all_bound to ptrdiff_t and has no .extent() member.
!
! Fortran:   PASS (gfortran/ifort x i4/i8 exit 0, stdout PASS, empty stderr)
! alforce:   FAIL (BUILD_FAIL — invalid static_cast from f2c::all_bound to ptrdiff_t)

module gap_fstrs_view_section_scalar_mod
  implicit none
  integer, parameter :: lc = 8

  interface check_content
    module procedure check_char_r1
    module procedure check_char_r2
  end interface check_content

contains

  subroutine check_char_r1(col_idx, array, ok)
    integer, intent(in) :: col_idx
    character(lc), intent(in) :: array(:)
    logical, intent(inout) :: ok
    character(lc) :: exp_val
    integer :: ii

    if (size(array) /= 2) then
      ok = .false.
      return
    end if
    do ii = lbound(array, 1), ubound(array, 1)
      write(exp_val, '(A,I1,A,I1)') 'R', ii, 'C', col_idx
      if (trim(array(ii)) /= trim(exp_val)) then
        ok = .false.
      end if
    end do
  end subroutine check_char_r1

  subroutine check_char_r2(array, ok)
    character(lc), intent(in) :: array(:, :)
    logical, intent(inout) :: ok
    integer :: ii

    do ii = lbound(array, 2), ubound(array, 2)
      call check_content(ii, array(:, ii), ok)
    end do
  end subroutine check_char_r2

end module gap_fstrs_view_section_scalar_mod

program gap_fstrs_view_section_scalar
  use gap_fstrs_view_section_scalar_mod, only : lc, check_content
  implicit none
  character(lc) :: table(2, 3)
  logical :: ok

  table(1, 1) = 'R1C1'
  table(2, 1) = 'R2C1'
  table(1, 2) = 'R1C2'
  table(2, 2) = 'R2C2'
  table(1, 3) = 'R1C3'
  table(2, 3) = 'R2C3'

  ok = .true.
  call check_content(table, ok)

  if (ok) then
    write(*, '(A)') 'PASS'
  else
    write(*, '(A)') 'FAIL'
    stop 1
  end if
end program gap_fstrs_view_section_scalar
