! gap_pointer_rank_remap_association — pointer rank remapping
! (F2018 9.7.1.3 / 10.2.2): a rank-2 pointer associated with a rank-3
! target through a pointer assignment with shape spec
!   view(1:ndim, 1:nat) => src
! must take the POINTER's own shape (ndim, nat), not the target's
! (3, nat, nat), and address elements in array element order of the
! target.
!
! Source: benchmark/027-dftd4/dftd4/src/dftd4/disp.f90
!   get_dispersion3_hessian:
!     real(wp), allocatable, target :: dcndr(:, :, :)
!     real(wp), pointer :: dr(:, :)
!     dr(1:ndim, 1:nat) => dcndr
! Prod cycle: src/dftd4/disp  Failure: dftd4 suite "analytical ATM Hessian"
!   max |H-Hnum| = 2.81257016198606E-06 (threshold 2e-7), ERROR STOP 1.
!
! Root cause (observed in the generated C++):
!   `dr(1:ndim, 1:nat) => dcndr` lowers to
!     dr.bind_to(dcndr);
!     dr.set_lbound(0, 1); dr.set_lbound(1, 1);
!   ptr_array::bind_to(Arr&) for a descriptor-shaped target calls
!   set_shape(_r, _e) with the TARGET's rank and extents (3, nat, nat),
!   so dr(ii, jj) indexes with stride extent(0) == 3 instead of ndim,
!   colliding different columns of the rank-2 remapped view.
!
! Fortran: PASS on all reference configs (prints "PASS 12 4 0").
! alforce: FAIL — generated binary reports wrong elements and stops.

program gap_pointer_rank_remap_association
  implicit none
  integer, parameter :: wp = kind(1.0d0)
  integer :: i, j, k, a, b, f, nat, ndim, nbad
  real(wp), allocatable, target :: src(:, :, :)
  real(wp), pointer :: view(:, :)
  real(wp) :: expect

  nat = 4
  ndim = 3 * nat
  allocate(src(3, nat, nat))
  do j = 1, nat
     do i = 1, nat
        do k = 1, 3
           src(k, i, j) = 1000.0_wp * j + 10.0_wp * i + real(k, wp)
        end do
     end do
  end do

  view(1:ndim, 1:nat) => src

  nbad = 0
  do j = 1, nat
     do i = 1, ndim
        ! view(i, j) is element number f of the target in array element
        ! order (F2018 9.7.1.3: the remapped association follows the
        ! target's storage sequence).
        f = (i - 1) + (j - 1) * ndim
        k = mod(f, 3) + 1
        a = mod(f / 3, nat) + 1
        b = f / (3 * nat) + 1
        expect = 1000.0_wp * b + 10.0_wp * a + real(k, wp)
        if (view(i, j) /= expect) nbad = nbad + 1
     end do
  end do

  if (size(view, 1) /= ndim .or. size(view, 2) /= nat) nbad = nbad + 100
  if (nbad /= 0) then
     print *, 'FAIL mismatches =', nbad, size(view, 1), size(view, 2)
     error stop 1
  end if
  print *, 'PASS', size(view, 1), size(view, 2), nbad
end program gap_pointer_rank_remap_association
