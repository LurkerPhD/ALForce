! gap_module_stub_line_truncation_variant — discriminating variant of
! gap_module_stub_line_truncation: the over-long stub line is a single long
! CHARACTER PARAMETER literal, which has NO comma break point.  A fix that
! only wraps array constructors (or only splits at commas) leaves this line
! truncated and the stub still fails to compile; only a wrapper that splits
! inside the literal itself passes both this case and the base case.
!
! The consumer prints len_trim + first/last 3 chars, proving the wrapped
! literal reassembles to exactly 150 'A's with no inserted blanks.
!
! Fortran:   PASS (needs -ffree-line-length-none for the long literal)
! deepf2c:   FAIL (BUILD_FAIL — stub compile truncated -> no long_str_mod.mod)
module long_str_mod
  implicit none
  integer, parameter :: NLEN = 150
  character(200), parameter :: LONG_STR = 'AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA'
contains
end module long_str_mod
