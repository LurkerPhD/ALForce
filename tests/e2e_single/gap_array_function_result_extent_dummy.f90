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
! called from src/json_file_module.F90 as a NESTED ACTUAL ARGUMENT, with no
! assignment target of its own:
!     call me%json_file_add_string_vec(to_unicode(path), to_unicode(vec), ...)
! where `to_unicode` is a generic interface resolving to `to_uni_vec` for an
! array actual.
!
! Failure mode: an array-valued function whose RESULT EXTENT is written in
! terms of one of the callee's own dummy parameters (`size(str)`, `len(str)`,
! `n`) has no caller-side array to take the shape from when the call lands in
! an EXPRESSION CONTEXT (no assignment target -- e.g. it is an actual argument
! of an enclosing call).  The expression path can only size the hidden result
! temporary from the DEFINING side, so it requires the extent to be a literal
! and raises E030 instead.
!
! ROOT CAUSE (narrowed by experiment):
!   * `w = doubled(v)` with a caller-side array target  -> PASSES
!     (the caller's own declared symbol supplies the descriptor shape)
!   * `print *, doubled([1,2,3])` (expression context)  -> FAILS (this case)
!   * explicit-shape result, e.g. `integer :: f(3)`     -> PASSES
!     (tests/e2e_multi/gap_array_function_scalar_abi covers that shape)
!   So the gap is the expression-context result descriptor, not the
!   array-function ABI as a whole and not the intrinsic extent spelling.
!
! Structurally the caller HAS the information the lowering lacks: the actual
! argument `v` passed to `doubled` fixes the extent as `size(v)` in the
! caller's scope.  The lowering hard-fails rather than reading it from the
! call's own actual-argument list.
!
! gfortran: PASS (prints `2 4 6` and the self-check line, exit 0)
! alforce:  FAIL (E030, no .cpp produced)
module gap_arrfn_extent

  implicit none

contains

  !> Result extent is written in terms of the dummy parameter `v`.
  pure function doubled(v)
    integer, dimension(:), intent(in) :: v
    integer, dimension(size(v))       :: doubled
    doubled = 2*v
  end function doubled

end module gap_arrfn_extent

program gap_arrfn_extent_main

  use gap_arrfn_extent

  implicit none

  integer :: a(3)
  logical :: ok

  a = [1, 2, 3]

  ! The array-valued result is consumed directly -- an actual argument of the
  ! I/O statement, with no assignment target to carry the descriptor shape.
  write (*, '(3I4)') doubled(a)

  ok = all(doubled(a) == [2, 4, 6])
  if (ok) then
    write (*, '(a)') 'PASS: gap_array_function_result_extent_dummy'
  else
    write (*, '(a)') 'FAIL: gap_array_function_result_extent_dummy'
  end if

  if (.not. ok) stop 1

end program gap_arrfn_extent_main
