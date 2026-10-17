! ------------------------------------------------------------------------
! Mechanism: ``IMPURE`` is one of the two prefixes a subprogram header may
! carry (F2018 R1527 ``prefix [prefix]``, IMPURE being the explicit
! spelling of an elemental procedure that is not pure).  It was not
! consumed, so the whole header line was skipped and the procedure's
! remaining statements leaked out as a SECOND implied program — rejected
! as V005 "Duplicate function name: implied_program".
!
! gfortran.dg/finalize_55.f90 and .../maxval_arg_eval_count.f90 both write
! ``impure elemental function``.
! ------------------------------------------------------------------------
program main
  implicit none
  integer :: r
  r = bump(5)
  print *, r
contains
  impure elemental function bump (x)
    integer, intent(in) :: x
    integer :: bump
    bump = x + 100
  end function bump
end program main
