! ------------------------------------------------------------------------
! Mechanism: a preprocessed free-format unit includes a C header whose body
! is a C-style block comment (slash-star ... star-slash).  PRIMA shape: every
! ``fortran/common`` source with a ``.F90`` suffix opens with
! ``#include "ppf.h"``, and ppf.h's first lines are this exact block comment
! containing "in July 2020.").
!
! The Fortran reference removes the comment in translation phase 3, so only
! the declarations after it matter.  alforce's include expansion keeps the
! comment text and re-lexes it in free form: the star-led prose line becomes
! operators plus identifiers, and the scanner merges a name followed by
! digits (``July 2020`` -> ``July2020``).  The merged token's normalized
! value has no exact contiguous span in the source, so the source-cursor
! adapter raises
!   "lexer token value cannot be mapped to one exact source interval".
! The file produces no SourceProgram at all, conversion emits only a
! fallback stub for it, and every unit that USEs its module is reported
! "unresolved module".
!
! Fortran: PASS (prints "PASS")
! alforce: BUILD_FAIL (no .cpp produced for main.F90)
! ------------------------------------------------------------------------
#include "prose.inc"

program block_comment_in_include
  implicit none

  integer, parameter :: EXPECTED = 21
  integer :: v

  v = 21
  if (v == EXPECTED) then
    print '(A)', 'PASS'
  else
    print '(A)', 'FAIL'
  end if
end program block_comment_in_include
