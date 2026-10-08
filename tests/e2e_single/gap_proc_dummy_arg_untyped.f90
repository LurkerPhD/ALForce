! gap_proc_dummy_arg_untyped — a PROCEDURE-dummy passed as an ACTUAL argument
! to another procedure is left untyped, and the H008 gate then rejects the
! CALLING unit with
!   "unit '...' contains an untyped expression (HirVariable)"
! so no .cpp is produced for the whole file.
!
! Source: benchmark/016-json-fortran/json-fortran/src/json_file_module.F90
!   line 3107:  subroutine json_file_traverse(me,traverse_callback)
!   line 3109:      procedure(json_traverse_callback_func) :: traverse_callback
!   line 3114:      call me%core%traverse(me%p,traverse_callback)
!   build_jsonfortran/pipeline.log line 23:
!     error[H008]: unit 'JSON_FILE_TRAVERSE' contains an untyped expression
!                  (HirVariable)
!
! Root cause (analysis, not a type-resolution gap):
!   The dummy is DECLARED by a `PROCEDURE(iface) :: name` statement, whose
!   attributes are META (is_meta=True), so it contributes no cpp_type.  The
!   declaration does put the name in the unit's `declared` set, which is why
!   ImplicitResolverPass deliberately does NOT mint it as an implicit local
!   (an implicit REAL would have been the wrong type anyway) — see
!   `_collect_declared_names` / `_type_undeclared_vars`.  The unit is
!   `IMPLICIT NONE`, so there is no implicit rule left to fall back on either.
!   `ExprTypeResolutionPass` consequently has no branch for "a name that the
!   scope answered as a variable, whose declaration shape says it is a
!   procedure designator", and returns None.
!
!   Note the declaration itself is parsed correctly — the node is a plain
!   `HirVariable('cb')` used as a whole ACTUAL ARGUMENT, not a member access.
!   The defect is that no pass gives a procedure-designator reference a type;
!   whether the forwarded dummy is a SUBROUTINE (this case) or a FUNCTION
!   (whose result is used) makes no difference.
!
! Not covered here on purpose: the corpus forwards through a TYPE-BOUND call
! (`me%core%traverse(...)`); that shape is
! gap_proc_dummy_arg_untyped_variant.f90.  A dummy CALLED directly (rather
! than forwarded) already converts — see gap_proc_ptr_component.f90.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL (H008 — untyped HirVariable, no .cpp produced)

module gap_pda_mod
  implicit none

  integer :: n_calls = 0

  abstract interface
    subroutine cb_iface(x)
      implicit none
      integer, intent(in) :: x
    end subroutine cb_iface
  end interface

contains

  subroutine forward_it(cb)
    implicit none
    procedure(cb_iface) :: cb
    call consume(cb)
  end subroutine forward_it

  subroutine consume(cb)
    implicit none
    procedure(cb_iface) :: cb
    call cb(7)
  end subroutine consume

end module gap_pda_mod


subroutine gap_pda_record(x)
  use gap_pda_mod, only: n_calls
  implicit none
  integer, intent(in) :: x
  n_calls = x
end subroutine gap_pda_record


program gap_proc_dummy_arg_untyped
  use gap_pda_mod
  implicit none
  external :: gap_pda_record

  call forward_it(gap_pda_record)

  print '(A,I0)', 'n_calls = ', n_calls
  if (n_calls == 7) then
    print '(A)', 'OK'
  else
    print '(A)', 'FAIL'
  end if
end program gap_proc_dummy_arg_untyped
