! gap_char_retbuf_result_width_through_call_variant — the same root cause as
! gap_char_retbuf_result_width_through_call, discriminated by a DIFFERENT
! leaf of the callee's result length specifier: here the actual bound to the
! `LEN(dummy)` leaf is a CHARACTER*(*) call whose result is DEFERRED
! (`character(len=:), allocatable`), i.e. the callee states NO length
! specifier at all — its width exists only in the value.
!
! The main test's discriminant is a specifier that EXISTS but whose leaves
! reach a user call through an intrinsic (`len(a)+len(b)` with b bound to
! `trim(echo(...))`); this one's is a specifier that is ABSENT.  Both must be
! answered from the value the call site materialized, and the two need
! separate answers in `_rewrite_len_spec` — hence two tests, so neither
! answer can be a proxy that merely agrees with the other's shape.
!
! Originating production failure: corpus 016-json-fortran, stem
!   test/jf_test_01.F90, state F2C_FAIL, g++ error at build time:
!       test/jf_test_01.cpp:58: error: '_f2c_retbuf_ucs4_join_default' was not
!           declared in this scope
!   source: json-fortran/test/jf_test_01.F90:60
!       write(error_unit,'(A)') 'JSON-Fortran version: '//json_fortran_version()
!   where json_fortran_version is declared at src/json_module.F90:91 with a
!   DEFERRED result (json_module.F90:95 `character(len=:),allocatable :: ver`),
!   so `CharLenPass` publishes no result length specifier for it.
!
! Semantic authority: `LEN(dummy)` is the length of the ACTUAL's value
!   (F2018 15.5.2.4 binding, 7.4.4.2 for the result) — and for a deferred
!   result the value's width is the only place it is stated.  The call site
!   already materialized that value (the caller's descriptor temporary), so
!   the inquiry over it is the answer; declining instead emitted the
!   undeclared bare `_f2c_retbuf_<fn>`.
!
! Fortran:  PASS (gfortran: compiles, prints the line then PASS, exit 0)
! alforce:  FAIL (generated C++ does not compile —
!                 error: '_f2c_retbuf_join2' was not declared in this scope;
!                 did you mean '_f2c_retbuf_join2_1'?)

module gap_crrwv_m
  implicit none
contains

  ! A DEFERRED-length result: the width is stated nowhere but in the value.
  function ver() result(r)
    character(len=:), allocatable :: r
    r = 'v1.2'
  end function ver

  ! The outer call whose result width must be answered from that value.
  pure function join2(a, b) result(r)
    character(len=*), intent(in) :: a, b
    character(len=len(a)+len(b)) :: r
    r = a // b
  end function join2

  ! The self-check: the printed value is the one the failing call site
  ! materialized, so a wrong width shows up as FAIL and not only as a
  ! character-level difference.
  subroutine check(got, want)
    character(len=*), intent(in) :: got, want
    write(*,'(A)') trim(got)
    if (trim(got) == trim(want)) then
       print '(A)', 'PASS'
    else
       print '(A)', 'FAIL'
    end if
  end subroutine check

end module gap_crrwv_m

program gap_char_retbuf_result_width_through_call_variant
  use gap_crrwv_m
  implicit none

  call check(join2('version: ', ver()), 'version: v1.2')

end program gap_char_retbuf_result_width_through_call_variant
