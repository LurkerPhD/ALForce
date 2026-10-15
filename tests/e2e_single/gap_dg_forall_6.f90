! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / forall_6.f90
! Red: CPP_BUILD_FAIL -- cluster runtime-header-defect
! Root cause (triage): the C++ runtime's own header does not compile for
! this type: use of deleted function ‘void std::vector<bool, _Alloc>::data()
! [with _Alloc = f2c::_no_init_alloca
! ------------------------------------------------------------------------

! PR fortran/30404
! Checks that we correctly handle nested masks in nested FORALL blocks.
! Contributed by Paul Thomas  <pault@gcc.gnu.org>
!
! { dg-do run }
  logical :: l1(2,2)
  integer :: it(2,2)
  l1(:,:) = reshape ((/.false.,.true.,.true.,.false./), (/2,2/))
  it(:,:) = reshape ((/1,2,3,4/), (/2,2/))
  forall (i = 1:2, i < 3)
    forall (j = 1:2, l1(i,j))
      it(i, j) = 0
    end forall
  end forall
!  print *, l1
!  print '(4i2)', it
  if (any (it .ne. reshape ((/1, 0, 0, 4/), (/2, 2/)))) STOP 1
end
