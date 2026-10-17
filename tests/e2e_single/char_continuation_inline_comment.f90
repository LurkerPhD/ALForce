! A character literal continued across physical lines may contain '!'
! (the literal's closing quote is the last character of the line).  The
! inline-comment stripper must respect the quote the PENDING logical line
! already opened, not start its string detection fresh on the continuation
! line.  Getting it wrong truncated the literal to `"Hello, world`.
program char_continuation_inline_comment
  character(40) c
  c = "Hello, &
         world!"
  if (c.ne."Hello, world!") STOP 1
  print '(A)', c
end program char_continuation_inline_comment
