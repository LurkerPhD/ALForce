! gap_local_param_array_implied_do_undeclared_variant — discriminating variant of
! gap_local_param_array_implied_do_undeclared.
!
! Same defect (a PARAMETER array whose initializer is an array constructor with
! an ac-implied-do is neither folded nor declared), but every observable is
! chosen to reject the PROXY fix:
!
!  * the VALUE is asserted at RUNTIME, element by element, and it is a
!    FUNCTION of the do-variable — ``[ (i*10, i=1,3) ]`` is [10,20,30], not
!    [0,0,0].  A fold that merely makes the declaration appear (rendering the
!    body once, or with the do-variable left as an unbound runtime name)
!    produces a WRONG VALUE and fails here, where the base case — whose whole
!    body is ``achar(i)`` of an ascending default-step range — would pass;
!
!  * an explicit STEP and a DESCENDING range are both present
!    (``[ (i, i=1,5,2) ]``, ``[ (i, i=3,1,-1) ]``).  The iteration count is
!    F2018 11.1.7.4.1's, not Python's ``range`` + 1: the naive
!    ``for e in range(start, end, step)`` truncates the descending case.
!    (Measured while developing this variant: the first implementation of the
!    fix produced ``down = {3}`` and this test caught it.)
!
!  * the same do-variable name is REUSED by two sibling segments of one
!    constructor with different ranges (``i=65,66`` then ``i=97,98`` — the
!    corpus shape), so a fix that binds the do-variable ONCE — before the
!    loop, the way a body rendered once would — produces {A,A,a,a} instead of
!    {A,B,a,b};
!
!  * a NESTED implied-do binds TWO do-variables (``((i*10+j, i=1,2), j=1,3)``),
!    in column-major order, so a fix that expands one level only leaves the
!    inner construct unexpanded and the whole constant undeclared.  (Measured
!    while developing this variant: the first implementation of the fix
!    handled one level and this test caught it.)
!
!  * one body is a CHARACTER concatenation of a literal with ``achar`` of the
!    do-variable (``'x'//achar(i)``), so the binding must be a genuine integer
!    wherever the CHAR/ACHAR family reads it — not a name left to the runtime;
!
!  * the resulting constant is READ AT RUN TIME, element by element, both as a
!    whole array (``any(tens /= [10,20,30])``) and by subscript
!    (``tens(2) == 20``): a "fix" that satisfies the build by turning the
!    constant into something that is not an addressable array is rejected.
!
!  * the do-variables are the unit's OWN runtime variables (``i``, ``j``, and
!    ``k``, which the implied-dos do NOT use): the construct's binding is
!    scoped to the construct (F2018 19.4(6)) — the fold must not leave the
!    binding behind, so assigning ``i = 7`` / ``j = 8`` afterwards must read
!    back 7 and 8, not the last iteration value the fold bound.
!
! Fortran:  PASS (gfortran -i4 and -fdefault-integer-8: compile, run, exit 0)
! alforce:  FAIL (BUILD_FAIL — the array is never declared)

module gap_implied_do_param_variant_mod
  implicit none
  ! A named constant the implied-do bounds are computed FROM — the fold reads
  ! it through the same constant table it binds the do-variable into.
  integer, parameter :: nmax = 10
contains

  subroutine check(fails)
    integer, intent(inout) :: fails
    integer :: i, j, k

    ! (1) value is a function of the do-variable, default step
    integer, parameter, dimension(3) :: tens = [ (i*10, i=1,3) ]
    ! (2) explicit step, and a descending range
    integer, parameter, dimension(3) :: odd  = [ (i, i=1,5,2) ]
    integer, parameter, dimension(3) :: down = [ (i, i=3,1,-1) ]
    ! (3) a bound computed from another named constant
    integer, parameter, dimension(2) :: offs = [ (nmax - i, i=1,2) ]
    ! (4) nested implied-do, two do-variables, column-major
    integer, parameter, dimension(6) :: grid = [ ((i*10+j, i=1,2), j=1,3) ]
    ! (5) two segments, same do-variable, different ranges (corpus shape)
    character(len=1), parameter, dimension(4) :: cs = &
        [ (achar(i), i=65,66), (achar(i), i=97,98) ]
    ! (6) CHARACTER constant built from an implied-do character
    character(len=2), parameter, dimension(2) :: pair = &
        [ ('x'//achar(i), i=48,49) ]

    fails = 0
    if (any(tens /= [10, 20, 30])) then
      write(*,'(A,3I4)') 'tens: ', tens; fails = fails + 1
    end if
    if (any(odd /= [1, 3, 5])) then
      write(*,'(A,3I4)') 'odd: ', odd; fails = fails + 1
    end if
    if (any(down /= [3, 2, 1])) then
      write(*,'(A,3I4)') 'down: ', down; fails = fails + 1
    end if
    if (any(offs /= [9, 8])) then
      write(*,'(A,2I4)') 'offs: ', offs; fails = fails + 1
    end if
    if (any(grid /= [11, 21, 12, 22, 13, 23])) then
      write(*,'(A,6I4)') 'grid: ', grid; fails = fails + 1
    end if
    if (any(cs /= ['A', 'B', 'a', 'b'])) then
      write(*,'(A,4A2)') 'cs: ', cs; fails = fails + 1
    end if
    if (any(pair /= ['x0', 'x1'])) then
      write(*,'(A,2A3)') 'pair: ', pair; fails = fails + 1
    end if
    ! The do-variable binding is scoped to the construct: the unit's own
    ! variables must come out of the fold untouched.  ``k`` is never a
    ! do-variable, and ``i``/``j`` are.
    i = 7
    j = 8
    k = 0
    if (i /= 7 .or. j /= 8 .or. k /= 0) then
      write(*,'(A,3I4)') 'i,j,k: ', i, j, k; fails = fails + 1
    end if
    ! The constants are still ordinary addressable arrays at run time: read
    ! by subscript as well as as a whole array (above).
    if (tens(2) /= 20 .or. cs(4) /= 'b' .or. pair(2) /= 'x1') then
      write(*,'(A)') 'runtime read: wrong'; fails = fails + 1
    end if
  end subroutine check

end module gap_implied_do_param_variant_mod

program gap_local_param_array_implied_do_undeclared_variant
  use gap_implied_do_param_variant_mod
  implicit none
  integer :: fails
  call check(fails)
  if (fails == 0) then
    write(*,'(A)') 'gap_local_param_array_implied_do_undeclared_variant: PASS'
  else
    write(*,'(A,I0)') 'gap_local_param_array_implied_do_undeclared_variant: FAIL count=', fails
    call exit(1)
  end if
end program gap_local_param_array_implied_do_undeclared_variant
