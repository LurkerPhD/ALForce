! Consumer of vparams_mod, in its OWN translation unit (a module PARAMETER has
! no link symbol, so a cross-file reference must be INLINED at the use site —
! that is the fold this variant exercises).
!
! Every referenced value is printed as an INTEGER, so the comparison judges the
! inquiry's VALUE, not the runtime's REAL field formatting.
subroutine vsub()
  use vparams_mod
  implicit none
  print '(A,I0,A,I0,A,I0)', 'nbase=', nbase, ' pbase=', pbase, &
       ' rbase=', rbase_i
  print '(A,I0,A,I0)', 'dbl_digits=', dbl_digits, ' sp_digits=', sp_digits
  if (nbase == pbase + 6 .and. pbase == rbase_i) then
    print '(A)', 'PASS: an inquiry is answered by its ARGUMENT, not by the'
    print '(A)', '      declaration it happens to be stored in'
  else
    print '(A)', 'FAIL: the inquiries disagree'
  end if
  ! DB_DIGITS is what the literal carries on its own (53 in every build); the
  ! build-dependent SP_DIGITS is printed for the diff, and is checked here
  ! against the consumer's OWN inquiry so the two folds must agree.
  if (dbl_digits == 53 .and. sp_digits == digits(1.0)) then
    print '(A)', 'PASS: a literal that spells its own kind is answered by it'
  else
    print '(A)', 'FAIL: dbl_digits/sp_digits answered a wrong model'
  end if
end subroutine vsub
