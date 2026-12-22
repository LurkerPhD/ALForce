! gap_ptr_comp_bounds_remap_section — derived-type pointer array component
! rank/bounds remapping onto a 1D pointer component section (F2018 10.2.2.3):
!   obj%view(0:max_n, 1:n_atom) => obj%mem_(1:data_len)
!
! Source: benchmark/035-dftbplus/dftbplus/src/dftbp/dftb/periodic.F90:919-920
!   subroutine allocateNeighbourArrays(neigh, maxNeighbour, nAtom, env):
!     neigh%iNeighbour(0:maxNeighbour, 1:nAtom) => neigh%iNeighbourMem_(1:dataLength)
!     neigh%neighDist2(0:maxNeighbour, 1:nAtom) => neigh%neighDist2Mem_(1:dataLength)
! Prod cycle: baseline mixed build (build_dftbplus/f2c_log/baseline.log)
! Failure: BUILD_FAIL in src/dftbp/dftb/periodic.cpp:664-665
!   error: no matching function for call to
!     'ptr_array_bind_section(f2c::fortran_array<int, 2>::slice_view<2>,
!                             f2c::fortran_array<int, 1>::slice_view<1>)'
!   error: no matching function for call to
!     'ptr_array_bind_section(f2c::fortran_array<double, 2>::slice_view<2>,
!                             f2c::fortran_array<double, 1>::slice_view<1>)'
!
! Root cause:
!   1. _lower_pointer_assignment (src/alforce/lowering/_stmt_alloc_ptr.py) only
!      extracts lhs_bound_list when tgt_tag == "ArrayRef", not "MemberArrayRef",
!      so obj%view(0:max_n, 1:n_atom) lowers to a slice_view<2> LHS instead of
!      obj.view + remap_bounds(...).
!   2. ptr_array_bind_section (src/alforce/runtime/fortran_descriptor.h) has no
!      overload binding a native-Fortran pointer descriptor fortran_array<T, N>&
!      to a descriptor slice_view<1>.
!   3. fortran_array lacks remap_bounds(...) to apply the pointer's own shape
!      and lower bounds.
!
! Fortran: PASS on all 4 reference configs (gfortran/ifort x i4/i8).
! alforce: FAIL (BUILD_FAIL).

module gap_ptr_comp_bounds_remap_mod
  implicit none
  integer, parameter :: dp = kind(1.0d0)

  type :: t_neigh
    integer, pointer :: ineigh(:,:) => null()
    real(dp), pointer :: dist2(:,:) => null()
    integer, pointer, private :: ineigh_mem_(:) => null()
    real(dp), pointer, private :: dist2_mem_(:) => null()
  end type t_neigh

contains

  subroutine alloc_neigh(neigh, max_n, n_atom)
    type(t_neigh), intent(inout) :: neigh
    integer, intent(in) :: max_n, n_atom
    integer :: data_len

    data_len = (max_n + 1) * n_atom
    if (associated(neigh%ineigh_mem_)) deallocate(neigh%ineigh_mem_)
    allocate(neigh%ineigh_mem_(data_len))
    if (associated(neigh%dist2_mem_)) deallocate(neigh%dist2_mem_)
    allocate(neigh%dist2_mem_(data_len))

    neigh%ineigh(0:max_n, 1:n_atom) => neigh%ineigh_mem_(1:data_len)
    neigh%dist2(0:max_n, 1:n_atom) => neigh%dist2_mem_(1:data_len)
  end subroutine alloc_neigh

  subroutine check_neigh(neigh, max_n, n_atom, nbad)
    type(t_neigh), intent(inout) :: neigh
    integer, intent(in) :: max_n, n_atom
    integer, intent(out) :: nbad
    integer :: i, j, idx, data_len

    nbad = 0
    data_len = (max_n + 1) * n_atom

    ! Check remapped bounds and shape
    if (lbound(neigh%ineigh, 1) /= 0 .or. ubound(neigh%ineigh, 1) /= max_n) nbad = nbad + 1
    if (lbound(neigh%ineigh, 2) /= 1 .or. ubound(neigh%ineigh, 2) /= n_atom) nbad = nbad + 1
    if (lbound(neigh%dist2, 1) /= 0 .or. ubound(neigh%dist2, 1) /= max_n) nbad = nbad + 1
    if (lbound(neigh%dist2, 2) /= 1 .or. ubound(neigh%dist2, 2) /= n_atom) nbad = nbad + 1

    ! Write via backing 1D storage, verify through remapped 2D pointer
    do idx = 1, data_len
      neigh%ineigh_mem_(idx) = 100 + idx
      neigh%dist2_mem_(idx) = real(idx, dp) * 0.25_dp
    end do

    idx = 0
    do j = 1, n_atom
      do i = 0, max_n
        idx = idx + 1
        if (neigh%ineigh(i, j) /= 100 + idx) nbad = nbad + 1
        if (neigh%dist2(i, j) /= real(idx, dp) * 0.25_dp) nbad = nbad + 1
      end do
    end do

    ! Write via remapped 2D pointer, verify mutations reach backing storage
    do j = 1, n_atom
      do i = 0, max_n
        neigh%ineigh(i, j) = j * 10 + i
        neigh%dist2(i, j) = real(j * 10 + i, dp) * 0.5_dp
      end do
    end do

    idx = 0
    do j = 1, n_atom
      do i = 0, max_n
        idx = idx + 1
        if (neigh%ineigh_mem_(idx) /= j * 10 + i) nbad = nbad + 1
        if (neigh%dist2_mem_(idx) /= real(j * 10 + i, dp) * 0.5_dp) nbad = nbad + 1
      end do
    end do
  end subroutine check_neigh

end module gap_ptr_comp_bounds_remap_mod

program gap_ptr_comp_bounds_remap_section
  use gap_ptr_comp_bounds_remap_mod
  implicit none
  type(t_neigh) :: neigh
  integer :: nbad

  call alloc_neigh(neigh, 2, 3)
  call check_neigh(neigh, 2, 3, nbad)

  if (nbad /= 0) then
    print *, 'FAIL', nbad
    error stop 1
  end if
  print *, 'PASS', lbound(neigh%ineigh, 1), ubound(neigh%ineigh, 1), &
      lbound(neigh%ineigh, 2), ubound(neigh%ineigh, 2), nbad
end program gap_ptr_comp_bounds_remap_section
