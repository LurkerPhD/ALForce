program gap_char_literal_trailing_quote
  ! A CHARACTER constant that ENDS with a character which must be escaped in
  ! a C++ string literal (`"` or `\`) and is concatenated with an adjacent
  ! literal.  String-concatenation constant folding must keep BOTH the escaped
  ! character and the closing delimiter of the folded C++ literal.
  implicit none

  character(len=72) :: msg, mid, bsl
  integer :: nfail

  nfail = 0

  ! (1) The leftmost-last operand ENDS with a double quote, so the folded
  !     C++ literal's content ends with the escape sequence \" and then needs
  !     its closing delimiter.
  msg = 'invalid sequence in string'//'"'

  ! (2) Control: the SAME character in the MIDDLE of the literal.  This
  !     already worked, so "contains a quote" alone is not the defect.
  mid = 'a'//'"'//'b'

  ! (3) An operand ENDS with a backslash, the other escaped character.
  bsl = 'path ends here'//'\'

  print '(A)', 'msg=['//trim(msg)//']'
  print '(A)', 'mid=['//trim(mid)//']'
  print '(A)', 'bsl=['//trim(bsl)//']'

  if (msg /= 'invalid sequence in string"') then
     print *, 'SELF-CHECK FAIL msg'
     nfail = nfail + 1
  end if
  if (mid /= 'a"b') then
     print *, 'SELF-CHECK FAIL mid'
     nfail = nfail + 1
  end if
  if (bsl /= 'path ends here\') then
     print *, 'SELF-CHECK FAIL bsl'
     nfail = nfail + 1
  end if

  if (nfail == 0) then
     print *, 'SELF-CHECK OK'
  else
     print *, 'SELF-CHECK FAILED', nfail
  end if
end program gap_char_literal_trailing_quote
