! A type-bound procedure call: `o%failed()` resolves the binding `failed`
! against the declared type of `o`, and the binding's own body uses the
! passed-object dummy.  Both the call site and the binding body must have a
! resolved type for the member access; unresolved, the lowering reports
! H008 (untyped HirMemberAccess) and produces no .cpp.
module gap_tbp_mod
  implicit none
  type :: counter_t
    integer :: n = 0
  contains
    procedure :: is_zero => counter_is_zero
  end type counter_t
contains
  logical function counter_is_zero(self)
    class(counter_t), intent(in) :: self
    counter_is_zero = self%n == 0
  end function counter_is_zero
end module gap_tbp_mod

program gap_type_bound_procedure_call
  use gap_tbp_mod
  implicit none
  type(counter_t) :: c
  c%n = 0
  print '(L1)', c%is_zero()
  c%n = 7
  print '(L1)', c%is_zero()
end program gap_type_bound_procedure_call
