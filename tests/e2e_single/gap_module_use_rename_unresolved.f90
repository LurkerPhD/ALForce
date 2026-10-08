! Originating production failure:
!   corpus 016-json-fortran, stem test/jf_test_02.F90, state F2C_FAIL
!   error[H007]: unit 'TEST_2' references variable 'json_ck' which resolves
!                to no symbol in the scoped symbol table   (x5)
!   error[H008]: unit 'TEST_2' contains an untyped expression ... cpp_type=None
!   -> generator error, no .cpp produced
!
! Failure mode: a USE rename performed *inside a MODULE* is not registered in
! that module's scope, so the renamed symbol cannot be resolved when it is
! referenced as an expression -- neither by the re-exporting module itself nor
! by a consumer of it.
!
! Here `gap_kinds` declares `ck`; `gap_facade` re-exports it under the renamed
! name `json_ck` via `use gap_kinds, only: json_ck => ck`; the program uses
! `gap_facade` and reads `json_ck` as a value.  This is exactly the
! json-fortran shape: `json_module` does
!   `use json_kinds, only: json_CK => CK, ...`
! and its consumers read `json_CK` in expressions (e.g. `achar(8,kind=json_CK)`)
! without naming it in their own `use ... only:` list.
!
! ROOT CAUSE (narrowed by experiment):
!   * rename inside a PROGRAM + expression reference      -> PASSES
!     (tests/e2e_single/module_use_rename.f90 covers this shape)
!   * plain re-export of an unrenamed name                -> PASSES
!   * a bare name from the same facade used in a KIND selector of a
!     DECLARATION                                        -> PASSES
!   * rename inside a MODULE, then referenced as an expression operand
!     -> FAILS (this case)
!   So the gap is the module-scope renamed re-export, exercised through an
!   expression reference; it is not specific to character kinds.
!
! Reference: gfortran accepts this program and prints the lines below.

module gap_kinds
    implicit none
    integer, parameter, public :: ck = selected_char_kind('DEFAULT')
end module gap_kinds

module gap_facade
    use gap_kinds, only: json_ck => ck
    implicit none
end module gap_facade

program gap_module_use_rename_unresolved
    use gap_facade
    implicit none
    character(kind=json_ck,len=:),allocatable :: s

    s = 'ok'
    write(*,'(A,I0)') 'ck = ', json_ck
    write(*,'(A,A)')  's  = ', s
end program gap_module_use_rename_unresolved
