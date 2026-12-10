! gap_error_stop_with_character_message — `error stop <character variable>`
! must COMPILE and, when reached, print "ERROR STOP <msg>" and ABORT (SIGABRT).
!
! Source: benchmark/025-fftpack, test/example assert helpers:
!   call assert(cond, "msg") with `if (.not. ok) error stop description`
! where `description` is `character(len=*)`.  The generated code lowered
! `error stop description` to `f2c::stop(description)` — and `description` is
! an `f2c::fstring_view` (a pointer+length pair, NOT NUL-terminated), for
! which `stop.h` has NO overload → `no matching function for call to
! stop(fstring_view&)` → BUILD_FAIL.  It also CONFLATED error stop with plain
! stop (exit 0) instead of aborting.
!
! This case runs the error-stop branch only when an argument asks for it, so
! the default run exits 0 and prints its normal output (the CTest comparison
! holds); the point pinned here is that the `error stop <char-var>` construct
! must BUILD.  alforce before the fix: BUILD_FAIL (no .cpp compiles).
program gap_error_stop_with_character_message
    implicit none
    character(len=32) :: who

    who = "boom"
    call maybe_fail(0, who)
    print '(A)', 'completed normally'
    print '(A)', 'PASS'
contains
    subroutine maybe_fail(code, description)
        integer, intent(in) :: code
        character(len=*), intent(in) :: description
        if (code /= 0) error stop description
    end subroutine maybe_fail
end program gap_error_stop_with_character_message
