! ------------------------------------------------------------------------
! Mechanism: a whole-array SECTION whose base is a derived-type array —
! ``a1(:)%k`` — is a part reference whose base object is the ARRAY the
! section denotes (F2018 9.7.2).  The member chain stopped at the section
! node instead of continuing into its element type, so the member stayed
! untyped (H008) and, once typed, was still lowered as a member access on
! the container.
!
! gfortran.dg/forall_1.f90, .../internal_pack_14.f90,
! .../arrayio_derived_1.f90.
! ------------------------------------------------------------------------
program main
  implicit none
  type a
    integer :: k
  end type a
  type(a) :: a1(10)
  integer :: i1(10), i
  do i = 1, 10
    i1(i) = i
  end do
  a1(:)%k = i1(1:10)
  print *, a1(1)%k, a1(10)%k
end program main
