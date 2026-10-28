! A CHARACTER ARRAY ELEMENT as an internal file, where the array is a MODULE
! variable rather than a local.  The parser cannot see a cross-unit module
! symbol, so ``rec(k)`` reaches the lowering as a CALL node carrying the
! subscript in its argument list, not as an indexed reference.
!
! What the statement MEANS does not depend on how it was spelled: the
! internal file is ONE element (F2018 12.6.2.2 — a character array's records
! are its elements, and a subscripted designator selects one of them), so the
! record must land in element ``k`` and nowhere else.
!
! Reading the subscript from only one of the two node shapes answers "no
! indices" and calls the whole array the internal file.  That is observable
! twice: the record goes to the wrong storage (elements 1 and 3 below stay
! blank), and the generated call asks a fixed-length element for the
! ``capacity()``/``data()`` members of its own type.
module ifile_mod
  implicit none
  ! INITIALIZED, because what the case asserts about the elements the
  ! statement does NOT write must be their defined value.  An uninitialized
  ! module array lives in static storage and holds whatever the processor
  ! left there (gfortran leaves NULs), so a comparison against it would be
  ! comparing undefined content and could not tell a correct write from an
  ! incorrect one.
  character(len=8) :: rec(3) = '        '
end module

program ifile_elem
  use ifile_mod, only: rec
  implicit none
  integer :: k

  k = 2
  write(rec(k), '(I4)') 42
  print '(A)', '[' // rec(k) // ']'
  print '(A)', '[' // rec(1) // ']'
  print '(A)', '[' // rec(3) // ']'
end program
