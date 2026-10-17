! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / allocate_char_star_scalar_1.f90
! Red: CPP_BUILD_FAIL -- cluster char-string-runtime
! Root cause (triage): the C++ character runtime's API does not match the
! emitted call: ‘class f2c::fstring_view’ has no member named ‘resize’;
! did you mean ‘size’?
! ------------------------------------------------------------------------

! { dg-do compile }
! Tests the patch for PR26038 that used to ICE in gfc_trans_allocate
! for the want of a string_length to pass to the library.
! Contributed by hjl@lucon.org && Erik Edelmann  <eedelmanncc.gnu.org>
module moo

contains

    subroutine foo(self)
        character(*) :: self
        pointer :: self

        nullify(self)
        allocate(self)          ! Used to ICE here
        print *, len(self)
    end subroutine

end module moo


program hum

    use moo

    character(5), pointer :: p
    character(10), pointer :: q

    call foo(p)
    call foo(q)

end program hum
