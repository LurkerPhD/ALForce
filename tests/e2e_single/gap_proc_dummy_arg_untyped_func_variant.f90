! gap_proc_dummy_arg_untyped_func_variant — the SAME defect in its FUNCTION
! spelling, with the procedure dummy forwarded in a NON-LAST argument
! position and its result actually used.
!
! Source: benchmark/016-json-fortran/json-fortran/src/json_file_module.F90
!   line 3107:  subroutine json_file_traverse(me,traverse_callback)
!   line 3109:      procedure(json_traverse_callback_func) :: traverse_callback
!   line 3114:      call me%core%traverse(me%p,traverse_callback)
! (the parent case, gap_proc_dummy_arg_untyped.f90, is the same shape with a
!  PROCEDURE dummy that is a SUBROUTINE; the sibling variant is the
!  type-bound spelling of that same call form.)
!
! Why this file exists next to the parent and its type-bound sibling:
!   Two axes the parent does not exercise, each of which a plausible proxy fix
!   satisfies while still failing here.
!
!   1. POSITION.  In the parent and in the sibling the forwarded dummy is the
!      LAST (in the sibling, the only) actual.  A fix that special-cases "the
!      argument in last position" (or the callee name, or the single-argument
!      call) passes both and fails here, where ``cb`` is the FIRST of two
!      actuals.  The root cause is a property of the NAME — it is a procedure
!      dummy — not of where it appears in the actual-argument list.
!
!   2. ROLE.  This dummy is a FUNCTION, so the SAME name is both a designator
!      (forwarded by ``call gap_pda_f_consume(cb, r)``) and a CALL whose
!      result is used (``r = cb(7)``).  Those two roles must be typed
!      differently: the designator is a code address, the call's value is the
!      interface's RESULT type.  The reference must therefore be typed by the
!      role it plays, not by the name alone — the fix states the address on
!      the BARE-NAME reference and leaves the call's result to the interface
!      the declaration names.
!
! The interface is declared in each unit (F2018 R1512), the same spelling
! the LAPACK corpus uses, so nothing here leans on the letter of the name.
!
! Fortran:   PASS (compiles & runs; self-check prints OK)
! alforce:   BUILD_FAIL — the forwarded actual is emitted as ``&cb``, the
!            address of a name that is never declared in the generated C++
!            (the parameter is the opaque ``_p_cb`` slot), so g++ rejects it.
!            This file has the call in the ``CALL`` form, so it reaches
!            lowering and fails there rather than at the pre-lowering H008
!            gate that stops the parent (whose spelling leaves the designator
!            untyped in a way the gate catches first).  Both are the same
!            defect — a procedure dummy forwarded as an actual with no
!            answer for its type — and the ROLE arm of the fix is what this
!            file pins down.

module gap_pda_f_mod
  implicit none
  integer :: total = 0
end module gap_pda_f_mod


subroutine gap_pda_f_forward(cb, r)
  use gap_pda_f_mod, only: total
  implicit none
  interface
    integer function iface(x)
      implicit none
      integer, intent(in) :: x
    end function iface
  end interface
  procedure(iface) :: cb
  integer, intent(out) :: r
  call gap_pda_f_consume(cb, r)
end subroutine gap_pda_f_forward


subroutine gap_pda_f_consume(cb, r)
  use gap_pda_f_mod, only: total
  implicit none
  interface
    integer function iface(x)
      implicit none
      integer, intent(in) :: x
    end function iface
  end interface
  procedure(iface) :: cb
  integer, intent(out) :: r
  r = cb(7)
  total = r
end subroutine gap_pda_f_consume


integer function gap_pda_f_record(x)
  implicit none
  integer, intent(in) :: x
  gap_pda_f_record = x * 2
end function gap_pda_f_record


program gap_proc_dummy_arg_untyped_func_variant
  use gap_pda_f_mod, only: total
  implicit none
  integer, external :: gap_pda_f_record
  integer :: r

  call gap_pda_f_forward(gap_pda_f_record, r)

  print '(A,I0)', 'total = ', total
  if (total == 14) then
    print '(A)', 'OK'
  else
    print '(A)', 'FAIL'
  end if
end program gap_proc_dummy_arg_untyped_func_variant
