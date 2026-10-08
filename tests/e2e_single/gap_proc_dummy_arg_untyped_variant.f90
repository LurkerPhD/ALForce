! gap_proc_dummy_arg_untyped_variant — the corpus's OWN spelling of the
! untyped-procedure-dummy defect: the dummy is forwarded through a
! TYPE-BOUND call, `call obj%run(cb)`, exactly as json_file_module.F90 does
! with `call me%core%traverse(me%p,traverse_callback)`.
!
! Source: benchmark/016-json-fortran/json-fortran/src/json_file_module.F90
!   line 3114:  call me%core%traverse(me%p,traverse_callback)
!   (the binding is `traverse => json_file_traverse` on type json_file, and
!    the callee's own binding is `traverse => json_traverse` on json_core)
!
! Why this file exists next to the parent case
! (gap_proc_dummy_arg_untyped.f90):
!   The parent forwards through a PLAIN module-procedure call.  A fix that
!   only widens the "call to a module procedure" path — or that special-cases
!   the argument position (last) or the callee name — satisfies the parent
!   and still fails here.  The discriminating axis is therefore the CALL
!   FORM: a bound (component) call's actual arguments go through the same
!   expression walk as any other call, so a root-cause fix must give the
!   procedure-designator reference a type before the call is lowered, not
!   inside one call-form's handling.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   FAIL (H008 — untyped HirVariable, no .cpp produced)

module gap_pda_v_mod
  implicit none

  integer :: n_calls = 0

  abstract interface
    subroutine cb_iface(x)
      implicit none
      integer, intent(in) :: x
    end subroutine cb_iface
  end interface

  type :: engine_t
  contains
    procedure, public :: run => engine_run
  end type engine_t

contains

  subroutine engine_run(me, cb)
    implicit none
    class(engine_t), intent(inout) :: me
    procedure(cb_iface) :: cb
    call cb(9)
  end subroutine engine_run

  subroutine drive(cb)
    implicit none
    procedure(cb_iface) :: cb
    type(engine_t) :: e
    call e%run(cb)
  end subroutine drive

end module gap_pda_v_mod


subroutine gap_pda_v_record(x)
  use gap_pda_v_mod, only: n_calls
  implicit none
  integer, intent(in) :: x
  n_calls = x
end subroutine gap_pda_v_record


program gap_proc_dummy_arg_untyped_variant
  use gap_pda_v_mod
  implicit none
  external :: gap_pda_v_record

  call drive(gap_pda_v_record)

  print '(A,I0)', 'n_calls = ', n_calls
  if (n_calls == 9) then
    print '(A)', 'OK'
  else
    print '(A)', 'FAIL'
  end if
end program gap_proc_dummy_arg_untyped_variant
