! ------------------------------------------------------------------------
! A POINTER associated with a STEPPED array section keeps the section's
! stride (F2018 9.7.1 / 9.7.1.1): ``p => a(1:9:2)`` designates every second
! element, ``size(p)`` is the section's count, and every section of ``p``
! walks those elements — never the storage between them.
!
! Covers the association itself, the container's indexing, its open-bound
! and stepped sub-sections, and write-through to the target.
! ------------------------------------------------------------------------

program strided_ptr_assoc
  implicit none
  integer, target :: a(10)
  integer, pointer :: p(:)
  integer :: i

  a = [(i, i = 1, 10)]
  p => a(1:9:2)
  print *, size(p), p
  print *, p(2:)
  print *, p(:3)
  print *, p(1:4:2)
  do i = 1, size(p)
     print *, p(i)
  end do
  p(2) = 99
  print *, a
end program strided_ptr_assoc
