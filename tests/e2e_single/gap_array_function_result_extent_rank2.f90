! gap_array_function_result_extent_rank2 — DISCRIMINATING VARIANT.
!
! Same family as gap_array_function_result_extent_scalar_dummy (an
! array-valued function whose result EXTENT names a callee dummy, reached in
! an expression context with no assignment target), but the result is RANK 2
! and its extent is a BARE variable (`dimension(n, n)`), not an intrinsic
! expression (`size(v)`):
!
!   * RANK-2 kills a "handle the rank-1 result descriptor only" repair — the
!     existing cases (`doubled(a)`, `head(a, n)`, `tagged(vec)`) are all
!     rank 1, so a fix that special-cased rank 1 would pass all three and
!     still leave every rank-2 result temp unsized.
!   * A BARE-VARIABLE extent kills a "re-render the extent when it is a
!     parsed EXPRESSION" repair.  `array_layout` renders a bound either from
!     a parsed expression (`upper_expr`) or from the bare name (`dim_expr`),
!     and only the first form consulted the caller-side binding resolver: a
!     name-based extent silently kept the CALLEE's own identifier, so the
!     generated C++ named a variable the caller never declares
!     (`error: 'n' was not declared in this scope`).  The scalar_dummy case
!     hid that behind a caller variable of the SAME name; here the actual
!     bound to `n` is a LITERAL (`block2(a, 2)`), so no caller-side `n`
!     exists to accidentally resolve.
!
! The call site is the shape the corpus uses: the array-valued result is a
! nested actual argument of an enclosing call, with no assignment target of
! its own (`call emit(block2(a, 2))`).
!
! gfortran: PASS (prints the 2x2 block + self-check line, exit 0)
module gap_arrfn_rank2

  implicit none

  private
  public :: show

contains

  !> Result extent names the SCALAR dummy `n`, in BOTH dimensions (rank 2).
  pure function block2(a, n)
    integer, dimension(:), intent(in) :: a
    integer, intent(in) :: n
    integer, dimension(n, 2) :: block2
    integer :: i
    do i = 1, n
      block2(i, 1) = a(i)
      block2(i, 2) = a(i) * 10
    end do
  end function block2

  subroutine show(a, ok)
    integer, dimension(:), intent(in) :: a
    logical, intent(out) :: ok
    integer :: want(2, 2)

    ! Column-major flatten of block2(a, 2) with a = [1, 2]:
    !   (1,1)=1 (2,1)=2 (1,2)=10 (2,2)=20
    want = reshape([1, 2, 10, 20], [2, 2])
    ok = all(block2(a, 2) == want)
    ! Second expression-context use: the hidden result temporary is handed to
    ! another assumed-shape dummy.
    call emit(block2(a, 2))
  end subroutine show

  subroutine emit(m)
    integer, dimension(:, :), intent(in) :: m
    write (*, '(4I4)') m
  end subroutine emit

end module gap_arrfn_rank2

program gap_arrfn_rank2_main

  use gap_arrfn_rank2

  implicit none

  integer :: a(3)
  logical :: ok

  a = [1, 2, 3]
  ok = .false.
  call show(a, ok)

  if (ok) then
    write (*, '(a)') 'PASS: gap_array_function_result_extent_rank2'
  else
    write (*, '(a)') 'FAIL: gap_array_function_result_extent_rank2'
    stop 1
  end if

end program gap_arrfn_rank2_main
