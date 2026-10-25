! ------------------------------------------------------------------------
! Source: minimal reduction of gcc-15 gfortran.dg / deferred_character_8.f90
! Red before the fix: CPP_BUILD_FAIL -- the elemental expansion of
! ``char(ichar(a(:)(i:i)) + 4)`` read the SUBSTRING range (i:i) as the
! ELEMENT range, so the generator had the substring's width as its count
! and indexed ``a(i - 1 + i)``; the section writer then received a
! one-element generator where the section has ``size(a)`` elements.
! Root cause: HirSubstringRef's ``elem_substr_section`` flag (F2018 R918 —
! the subscripts select the ELEMENTS, the range slices each of them) was
! honoured by the READ path only, not by the element-wise expansion.
! ------------------------------------------------------------------------

program p
  character(4) :: a(2), b(2)
  integer :: i

  a = ['abcd', 'efgh']
  b = '....'
  do i = 1, 4
    b(:)(i:i) = char(ichar(a(:)(i:i)) + 4)
  end do
  ! every element is shifted, so the section's element COUNT (2) is what
  ! the expansion must walk -- not the substring width (1)
  if (any(b /= ['efgh', 'ijkl'])) stop 1
  print '(2A4)', b
end program
