! Originating production failure:
!   corpus 016-json-fortran, stem src/json_file_module.F90, state F2C_FAIL
!   error[E030]: HIR lowering: array-valued function 'to_uni_vec': result
!               extent 'f2c::size<f2c_i4>(str)' is not a compile-time constant
!               in the caller's scope -- the hidden result descriptor cannot
!               be built
!   -> generator error, no .cpp produced
!
! Source shape (json-fortran, src/json_string_utilities.F90):
!     pure function to_uni_vec(str)
!       character(kind=CDK,len=*), dimension(:), intent(in)   :: str
!       character(kind=CK,len=len(str)), dimension(size(str)) :: to_uni_vec
!       to_uni_vec = str
!     end function to_uni_vec
! reached as a NESTED ACTUAL ARGUMENT with no assignment target of its own:
!     call me%add_string_vec(to_unicode(path), to_unicode(vec), ...)
!
! DISCRIMINATING VARIANT (see gap_array_function_result_extent_dummy):
!   The existing case writes the extent as `size(v)`, i.e. derived from the
!   ARRAY dummy itself.  That leaves one cheap repair open -- "take the
!   extent from the actual argument that was bound to the dummy the extent
!   names".  Here the extent names a DIFFERENT, SCALAR dummy (`n`), which is
!   not an array in the caller's scope at all:
!
!       pure function head(a, n)
!         integer, dimension(:), intent(in) :: a
!         integer, intent(in) :: n
!         integer, dimension(n) :: head
!
!   The caller-side value that fixes the extent is the ACTUAL bound to `n`
!   (`head(a, n)` -> `n`), so a fix that reads the shape from the array
!   actual alone still cannot build this descriptor.  Conversely a fix that
!   maps extent identifiers back to the actuals of the SAME call covers both.
!   The pair therefore separates "extent from the array actual" from "extent
!   from an arbitrary dummy-named actual" as root-cause hypotheses.
!
!   The call site is the same shape the corpus uses: the array-valued result
!   is a nested actual argument of an enclosing call, with no assignment
!   target of its own (`call emit(head(a, n))`).
!
! gfortran: PASS (prints `1 2 3` + self-check line, exit 0)
! alforce:  FAIL (E030, no .cpp produced)
module gap_arrfn_scalar_extent

  implicit none

  private
  public :: show

contains

  !> Result extent is the SCALAR dummy `n`, not the array dummy.
  pure function head(a, n)
    integer, dimension(:), intent(in) :: a
    integer, intent(in) :: n
    integer, dimension(n) :: head
    integer :: i
    do i = 1, n
      head(i) = a(i)
    end do
  end function head

  subroutine show(a, n, ok)
    integer, dimension(:), intent(in) :: a
    integer, intent(in) :: n
    logical, intent(out) :: ok
    integer :: expected(3)

    expected = [1, 2, 3]
    ok = all(head(a, n) == expected)
    ! The array-valued result is consumed directly -- an actual argument of an
    ! enclosing call, with no assignment target to carry the descriptor shape.
    call emit(head(a, n))
  end subroutine show

  subroutine emit(v)
    integer, dimension(:), intent(in) :: v
    write (*, '(3I4)') v
  end subroutine emit

end module gap_arrfn_scalar_extent

program gap_arrfn_scalar_extent_main

  use gap_arrfn_scalar_extent

  implicit none

  integer :: a(5), n
  logical :: ok

  a = [1, 2, 3, 4, 5]
  n = 3
  ok = .false.
  call show(a, n, ok)

  if (ok) then
    write (*, '(a)') 'PASS: gap_array_function_result_extent_scalar_dummy'
  else
    write (*, '(a)') 'FAIL: gap_array_function_result_extent_scalar_dummy'
    stop 1
  end if

end program gap_arrfn_scalar_extent_main
