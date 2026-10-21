! ------------------------------------------------------------------------
! A procedure-POINTER dummy is a pointer OBJECT of the caller
!
! ``procedure(iface), pointer :: p`` declares an OBJECT whose value is a
! code address (F2018 R1512 + 5.3.16), not a procedure: the callee may
! ASSOCIATE it (``p => abs``), which DEFINES the actual (F2018 15.5.2.4).
! So the address of the caller's pointer variable crosses the ABI, not the
! address it holds — the reference compiler emits
! ``void s_out (real(kind=4) (*<T685>) () * p)`` / ``*p = ...``
! (verified: gfortran -fdump-tree-original).
!
! The by-value convention left the caller's pointer untouched, so the call
! through it after the return jumped to address 0.  The companion
! direction is checked too: an INTENT(IN) pointer dummy that the callee
! CALLS must be called through the pointer's VALUE, and an intrinsic used
! as the association target must be its standard-interface thunk (the
! runtime helper takes values while this ABI passes a void* per dummy).
!
! gfortran and ifort both build and run this with no output; exit 0.
! ------------------------------------------------------------------------
program proc_ptr_by_reference
  PROCEDURE(), POINTER :: cb
  PROCEDURE(REAL), POINTER :: magnitude
  INTEGER :: k

  k = 0
  cb => fill_code
  call call_through(cb, k)
  if (k /= 6) stop 1

  call point_at_abs(magnitude)
  if (.not. associated(magnitude)) stop 2
  if (magnitude(-3.0) /= 3.0) stop 3

  print *, 'ok'
contains
  subroutine fill_code(j)
    INTEGER, INTENT(OUT) :: j
    j = 6
  end subroutine

  subroutine call_through(p, i)
    PROCEDURE(), POINTER, INTENT(IN) :: p
    INTEGER, INTENT(OUT) :: i
    call p(i)
  end subroutine

  subroutine point_at_abs(p)
    PROCEDURE(REAL), POINTER, INTENT(OUT) :: p
    p => abs
  end subroutine
end program
