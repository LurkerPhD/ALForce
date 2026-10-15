! A STOP statement's stop-code is a CHARACTER VALUE, and the value of a
! character literal is defined by its DELIMITER: the literal is delimited by
! ONE quote character, its interior is the value, and a DOUBLED delimiter
! inside the interior means one delimiter character (F2018 7.4.4 / R724).
! So `'"'` is the one-character message `"`, and `'don''t'` is `don't`.
!
! alforce's parser turned a raw stop-code token into that value with
! `str.strip("'\"")`, which removes EVERY leading/trailing quote CHARACTER
! instead of one delimiter pair: it deleted the whole message for
! `stop '"'` (emitted `f2c::stop();`) and left `don''t` -- two apostrophes --
! for `stop 'don''t'` (emitted `f2c::stop("don''t");`).
!
! WHERE THE ASSERTION LIVES.  STOP writes its stop-code to STDERR, and the
! diff harness records STDOUT only (scripts_v2/util/f2c_diff.py: "stderr is
! NOT part of the record"), so the record this test compares CANNOT carry the
! message.  This file is therefore the gfortran-verified reference for the
! construct -- it proves both spellings still convert, build and terminate
! cleanly -- while the VALUE is asserted where the C++ compiler sees it:
! tests/unit/test_stop_message_is_the_literal_value.py drives these very
! statements through the real pipeline and pins the emitted `f2c::stop(...)`.
!
! The two WRITEs are the CONTROL.  They carry the SAME two quote-valued
! literals through the expression path, which already preserves them (and
! is in the record), so "the token happens to be quoted" alone is not the
! trigger -- the defect is the rule that converts a raw token to its value.
!
! Reference output (gfortran, exit status 0; the stop-code `"` goes to
! stderr as `STOP "`):
!     quote-val:["]
!     doubled-val:[don't]
program prog
  implicit none
  integer :: which

  write(*, '(A)') 'quote-val:[' // '"' // ']'
  write(*, '(A)') 'doubled-val:[' // 'don''t' // ']'

  which = 1
  if (which == 1) stop '"'          ! the message is the one character "
  if (which == 2) stop 'don''t'     ! the message is don't (doubled = one)
  stop "don""t"                     ! the same, delimited with the other quote
end program prog
