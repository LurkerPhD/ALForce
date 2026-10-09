! gap_generic_binding_absent_module_type — the CONVERTED unit.
!
! Source: benchmarks/016-json-fortran/json-fortran/test/jf_test_17.F90
!   (every `json%print(...)` / `json%get(...)` / `json%rename(...)` in unit
!    TEST_17 is a member access on a type declared in a module that is not
!    part of the conversion set; `print` is the GENERIC one)
!
! Only this file is converted to C++.  The module that declares 'box_t' is
! left Fortran, so ExprTypeResolutionPass cannot resolve the type of 'b' and
! the GENERIC type-bound references `b%put(...)` stay untyped => error[H008]
! (HirMemberAccess) and no .cpp is produced.
!
! Discriminating axis (measured with scripts_v2/run_pipeline.py):
!   generic   `call b%put(2.5_dp)`      on an absent type -> H008, no .cpp
!   non-generic `call b%put_real(2.5_dp)` on an absent type -> 0 errors, .cpp
!   either form, with the declaring module in the conversion set -> 0 errors
!   => the failure is specific to a GENERIC type-bound binding on a derived
!      type whose declaring module is absent from the conversion set.
!      (Plain component reads / non-generic bindings on an absent type are the
!      separate, already-covered case gap_absent_module_derived_type_member.)

subroutine gba_use(value, ok)
    use gba_mod
    implicit none

    real(dp), intent(out) :: value
    logical, intent(out)  :: ok

    type(box_t) :: b
    logical     :: ok_real, ok_int

    call b%put(2.5_dp)                 ! GENERIC type-bound call on an absent type
    ok_real = (abs(b%get_value() - 2.5_dp) < 1.0e-12_dp)
    call b%put(1)                      ! GENERIC, second specific of the same binding
    ok_int = (abs(b%get_value() - 1.0_dp) < 1.0e-12_dp)

    value = b%get_value()
    ok = ok_real .and. ok_int

end subroutine gba_use
