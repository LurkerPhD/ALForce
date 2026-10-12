! gap_local_char_param_concat_undeclared_variant — discriminating variant of
! gap_local_char_param_concat_undeclared.
!
! Same defect (a CHARACTER PARAMETER whose initializer is a concatenation is
! neither folded nor declared), but every operand and every observable byte
! is chosen to reject a PROXY fix:
!
!  * the VALUE is asserted at RUNTIME, byte for byte, not merely compiled:
!    the constants carry a control character (``achar(8)`` / ``achar(10)``)
!    and a backslash, so a fold that renders the characters but loses or
!    doubles them (an escaped-backslash round trip, a raw newline inside a C
!    literal, an embedded NUL read as the end of the string) produces a
!    WRONG VALUE rather than a build failure — the base case only proves the
!    unit compiles and scans one character;
!
!  * the concatenated constant is MODULE-scoped and reaches the user through
!    USE association (the base case's are unit-local), so a fix placed in the
!    unit-scope declaration path alone leaves this one undeclared/wrong;
!
!  * one operand is a SIBLING constant holding a control character
!    (``newline = achar(10)``), i.e. the operand's own value must be read as
!    characters — a fix that inlines each operand's rendered TEXT and
!    concatenates the texts re-escapes the backslash and yields different
!    bytes (json-fortran's ``jf_test_08`` shape);
!
!  * a concatenation names the SAME constant TWICE (``a//a``) — two
!    references, not a cycle — and one declaration declares SEVERAL named
!    constants (``hexnum = ..., valid_escape = ...``, toml-f's lexer shape),
!    each of which must take ITS OWN value's length;
!
!  * the set passed to SCAN is narrower than the haystack (a LEN=5 constant
!    against a LEN=* dummy), so a runtime fix that only widened the single
!    same-width SCAN overload still fails to compile (wannier90's
!    ``readwrite.F90`` shape).
!
! Fortran:  PASS (gfortran/ifort compile and run, prints the self-check, exit 0)
! alforce (before the fix): FAIL (BUILD_FAIL — 'specials' was not declared in
! this scope; and, once declared, wrong SCAN results / wrong constant bytes).

module gap_local_char_param_concat_variant_mod
  implicit none
  ! One module-scoped constant whose whole value is a concatenation of
  ! literals and one-character intrinsic calls, including a backslash and a
  ! control character.
  character(len=*), parameter :: specials = '"'//achar(92)//achar(8)//achar(47)
  ! Several named constants on ONE declaration, each with its own
  ! value-derived length (toml-f's ``hexnum`` / ``valid_escape`` shape).
  character(len=*), parameter :: hexnum = "0123456789abcdefABCDEF", &
                                 escape = "betnfr\"
  ! A concatenation that names the same constant twice: two references, not
  ! a cycle.
  character(len=*), parameter :: base2 = 'xy'
  character(len=*), parameter :: doubled = base2//base2
contains

  ! The same shape at unit scope, with the control character arriving from a
  ! SIBLING named constant.
  subroutine has_special(str, hit)
    character(len=*), intent(in) :: str
    integer, intent(out) :: hit
    character(len=*), parameter :: newline = achar(10)
    character(len=*), parameter :: doc = '{'//newline//'}'//achar(92)
    hit = 0
    if (scan(str, specials) > 0) hit = hit + 1
    if (scan(doc, specials) > 0) hit = hit + 1
  end subroutine has_special

  ! A LEN=5 set against a LEN=* haystack: SCAN's two operands have
  ! INDEPENDENT lengths.
  function first_punct(dummy) result(k)
    character(len=*), intent(in) :: dummy
    integer :: k
    character(len=5), parameter :: c_punc = " ,;-:"
    k = scan(dummy, c_punc)
  end function first_punct

  function doc_len() result(n)
    integer :: n
    character(len=*), parameter :: newline = achar(10)
    character(len=*), parameter :: d = '{'//newline//'}'//achar(92)
    n = len(d)
  end function doc_len

  function doc_bytes() result(r)
    character(len=*), parameter :: newline = achar(10)
    character(len=*), parameter :: d = '{'//newline//'}'//achar(92)
    character(len=4) :: r
    r = d
  end function doc_bytes
end module gap_local_char_param_concat_variant_mod

program gap_local_char_param_concat_variant
  use gap_local_char_param_concat_variant_mod
  implicit none
  integer :: hit, k, n, fails
  character(len=4) :: bytes

  fails = 0

  ! '"' 92 8 47 — a quote, a backslash, a backspace, a slash.
  if (len(specials) /= 4) then
    write(*,'(A,I0)') 'specials len: ', len(specials); fails = fails + 1
  end if
  if (ichar(specials(1:1)) /= 34 .or. ichar(specials(2:2)) /= 92 .or. &
      ichar(specials(3:3)) /= 8  .or. ichar(specials(4:4)) /= 47) then
    write(*,'(A)') 'specials bytes: wrong'; fails = fails + 1
  end if

  ! '{' 10 '}' 92
  n = doc_len()
  if (n /= 4) then
    write(*,'(A,I0)') 'doc len: ', n; fails = fails + 1
  end if
  bytes = doc_bytes()
  if (ichar(bytes(1:1)) /= 123 .or. ichar(bytes(2:2)) /= 10 .or. &
      ichar(bytes(3:3)) /= 125 .or. ichar(bytes(4:4)) /= 92) then
    write(*,'(A)') 'doc bytes: wrong'; fails = fails + 1
  end if

  ! SCAN over the module-scoped constant: 'a/b' holds the slash (position 2).
  call has_special('a/b', hit)
  if (hit /= 2) then
    write(*,'(A,I0)') 'hit: ', hit; fails = fails + 1
  end if
  call has_special('ab', hit)
  if (hit /= 1) then
    write(*,'(A,I0)') 'hit(no slash): ', hit; fails = fails + 1
  end if

  ! A narrower set than the haystack.
  k = first_punct('ab;cd')
  if (k /= 3) then
    write(*,'(A,I0)') 'punct: ', k; fails = fails + 1
  end if
  k = first_punct('abcd')
  if (k /= 0) then
    write(*,'(A,I0)') 'punct(none): ', k; fails = fails + 1
  end if

  ! Two constants on one declaration: each takes its OWN value's length.
  if (len(hexnum) /= 22) then
    write(*,'(A,I0)') 'hexnum len: ', len(hexnum); fails = fails + 1
  end if
  if (len(escape) /= 7) then
    write(*,'(A,I0)') 'escape len: ', len(escape); fails = fails + 1
  end if
  if (ichar(escape(7:7)) /= 92) then
    write(*,'(A,I0)') 'escape last: ', ichar(escape(7:7)); fails = fails + 1
  end if

  ! The same constant twice in one concatenation.
  if (len(doubled) /= 4) then
    write(*,'(A,I0)') 'doubled len: ', len(doubled); fails = fails + 1
  end if
  if (doubled /= 'xyxy') then
    write(*,'(A)') 'doubled value: wrong'; fails = fails + 1
  end if

  if (fails == 0) then
    write(*,'(A)') 'gap_local_char_param_concat_undeclared_variant: PASS'
  else
    write(*,'(A,I0)') 'gap_local_char_param_concat_undeclared_variant: FAIL count=', fails
    call exit(1)
  end if
end program gap_local_char_param_concat_variant
