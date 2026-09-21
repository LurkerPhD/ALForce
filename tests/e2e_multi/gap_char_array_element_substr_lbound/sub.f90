! gap_char_array_element_substr_lbound — the character array is declared with a
! NON-UNITY lower bound, and an element SUBSTRING selects an element by index.
!
! The runtime arr<T,N> carries its lower bound and its operator() subtracts it,
! so ``ftn(i)`` is correct for any declared bound.  The substring path used a
! flat ``ftn[(i) - 1]`` instead, which is only right when the bound is 1: with
! ``dimension(11:21)`` every element substring addressed element i-10, and
! every index above 11 walked off the front of the storage (size 11, valid
! slots 0..10).
!
! NASTRAN-95 has exactly this declaration in mds/nastran.f90:
!   character(len=80), dimension(11:21) :: ftn
! and reads it as ``ftn(15)(1:4) == 'NONE'`` to decide each file unit's name.
! The flat subscript made that comparison read element 5 — the 'NONE' default
! filler — so every unit took its default name and T00-00-1A printed
! ``(NONE )`` where the golden has ``(t00001a.ftn15 )``.
!
! Index 11 is chosen for the assertions because the pre-fix flat subscript
! lands on storage slot 10, which is IN bounds (element 21).  An index above 11
! would read out of bounds and make the reproduction nondeterministic.
!
! Each check below sets its own failure flag rather than returning early: the
! read and write emitters are SEPARATE code paths in CppSubstringRef and
! CppSubstringWrite, so a regression in either one must be visible on its own
! instead of being masked by whichever check happens to run first.
subroutine check()
  implicit none
  character(len=80), dimension(11:21) :: ftn
  character(len=80) :: whole
  integer :: i
  integer :: nbad

  nbad = 0

  do i = 11, 21
    ftn(i) = 'NONE'
  end do
  ftn(11) = 'AAAA-the-first-element'

  ! ── READ path: the substring must come from element 11, not slot 10 ──
  ! Pre-fix this compares element 21 ('NONE') against 'AAAA' and fails.
  if (ftn(11)(1:4) /= 'AAAA') then
    write(6,*) 'FAIL read: ', ftn(11)(1:4)
    nbad = nbad + 1
  end if

  ! ── WRITE path: the mirror of the read, on the same subscripting form ──
  ftn(11)(1:4) = 'ZZZZ'
  if (ftn(11)(1:4) /= 'ZZZZ') then
    write(6,*) 'FAIL write: ', ftn(11)(1:4)
    nbad = nbad + 1
  end if

  ! Cross-check the write through the PLAIN element path (operator(), correct
  ! even pre-fix).  A write that landed on slot 10 leaves element 11 untouched,
  ! so this is what catches a wrong write whose own read agrees with itself.
  whole = ftn(11)
  if (whole(1:4) /= 'ZZZZ') then
    write(6,*) 'FAIL write landed on another element: ', whole(1:4)
    nbad = nbad + 1
  end if

  if (nbad == 0) write(6,*) 'PASS'
end subroutine check
