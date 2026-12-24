! Converted C++ driver exercising native Fortran descriptors across states.
program gap_desc_state_addressing
  use gap_desc_state_mod
  implicit none
  integer, allocatable :: mat(:,:), picked(:,:)
  integer :: i, j

  call init_state()

  ! 1. Unallocated allocatable -> allocate and populate from C++
  write(*, '(A,L1)') 'INIT_UNALLOC:', allocated(unalloc)
  allocate(unalloc(3))
  unalloc = [11, 22, 33]

  ! 2. Allocated empty array (1:0)
  write(*, '(A,L1,1X,I0,1X,I0,1X,I0)') 'EMPTY:', allocated(empty_arr), &
      size(empty_arr), lbound(empty_arr, 1), ubound(empty_arr, 1)

  ! 3. Zero-width character array
  write(*, '(A,L1,1X,I0,1X,I0)') 'C0:', allocated(c0), size(c0), len(c0)
  call check_char0_dummy(c0(1:2))

  ! 4. Non-1 lower-bound 2D array read + scalar & slice write-back
  write(*, '(A,4(I0,1X))') 'NB_BOUNDS:', lbound(nb, 1), ubound(nb, 1), &
      lbound(nb, 2), ubound(nb, 2)
  write(*, '(A,I0,1X,I0)') 'NB_ELEM:', nb(-2, 0), nb(0, 2)
  nb(-1, 1) = 999
  nb(-2, 0:2) = [100, 101, 102]

  ! 5. Negative-stride pointer component read, contiguity check, and write-back
  write(*, '(A,L1,1X,3(I0,1X))') 'REV_BEFORE:', is_contiguous(h%rev), h%rev(1), h%rev(2), h%rev(3)
  h%rev = [60, 40, 20]
  write(*, '(A,3(I0,1X))') 'REV_AFTER:', h%rev(1), h%rev(2), h%rev(3)

  ! 6. Rank-reduced 1D pointer component read + write-back into nb(-1, 0:2)
  write(*, '(A,3(I0,1X))') 'ROWP_BEFORE:', h%rowp(1), h%rowp(2), h%rowp(3)
  h%rowp(1) = 500
  h%rowp(3) = 502

  ! 7. gfortran zero-span pack() result read + indexing
  allocate(mat(2, 5))
  do j = 1, 5
    do i = 1, 2
      mat(i, j) = j * 10 + i
    end do
  end do
  write(*, '(A,3(I0,1X))') 'SEL:', sel(1), sel(2), sel(3)
  picked = mat(:, sel)
  write(*, '(A,6(I0,1X))') 'PICKED:', picked

  ! 8. Reallocation from C++ (size 2 -> size 4)
  deallocate(buf)
  allocate(buf(4))
  buf = [70, 80, 90, 100]

  call verify_after_cpp()
  write(*, '(A)') 'PASS'
end program gap_desc_state_addressing
