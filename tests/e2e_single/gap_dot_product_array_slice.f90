      program gap_dot_product_array_slice
      ! Source: benchmarks/MYSTRAN/Source/LK1/LINK1/LINK0.f90 (line 606)
      ! Production cycle: LINK1/LINK0.f90   Failure: BUILD_FAIL
      ! GRID_SNORM(BGRID,:) = RSNORM(I,:) / DSQRT(DOT_PRODUCT(RSNORM(I,:), RSNORM(I,:)))
      ! deepf2c lowers DOT_PRODUCT(RSNORM(I,:), RSNORM(I,:)) to
      !   f2c::dot_product(rsnorm.slice({i,i},{0,0}), rsnorm.slice({i,i},{0,0}))
      ! but runtime f2c::dot_product only accepts const arr<T,N>&, not
      ! fortran_array<T,2>::slice_view<2> -> C++ compile error (BUILD_FAIL).
      ! Fortran:  passes (gfortran/ifort, i4/i8)
      ! deepf2c:  C++ build FAIL
      implicit none
      real(kind=8), allocatable :: rsnorm(:,:), grid_snorm(:,:)
      integer :: i

      allocate(rsnorm(3,3), grid_snorm(3,3))
      rsnorm(1,:) = (/ 1.0d0, 2.0d0, 2.0d0 /)
      rsnorm(2,:) = (/ 0.0d0, 0.0d0, 0.0d0 /)
      rsnorm(3,:) = (/ 0.0d0, 0.0d0, 0.0d0 /)

      i = 1
      grid_snorm(i,:) = rsnorm(i,:) / dsqrt(dot_product(rsnorm(i,:), rsnorm(i,:)))

      ! self-check: 1^2+2^2+2^2 = 9, norm = 3, normalized = (1/3, 2/3, 2/3)
      if (abs(grid_snorm(i,1) - 1.0d0/3.0d0) < 1.0d-12 .and. &
          abs(grid_snorm(i,2) - 2.0d0/3.0d0) < 1.0d-12 .and. &
          abs(grid_snorm(i,3) - 2.0d0/3.0d0) < 1.0d-12) then
        print *, 'PASS: normalized vector =', grid_snorm(i,:)
      else
        print *, 'FAIL: got', grid_snorm(i,:)
      end if

      deallocate(rsnorm, grid_snorm)
      end program gap_dot_product_array_slice
