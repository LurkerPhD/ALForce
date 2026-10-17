! ------------------------------------------------------------------------
! Source: gcc-15 gfortran.dg / zero_sized_3.f90
! Red: CPP_BUILD_FAIL -- cluster kind-or-array-scalar-mapping
! Root cause (triage): kind / array-vs-scalar mapping: no matching
! function for call to ‘count<f2c_i4>(f2c::array<f2c_l4, 1, f2c::abi>&)’
! ------------------------------------------------------------------------

! { dg-do run }
! Testcase for PR libfortran/31001
  implicit none

  integer :: i, j, k
  integer, allocatable :: mm(:)
  logical, allocatable :: mask(:)

  do i = 2, -2, -1
    do k = 0, 1
      allocate (mm(i), mask(i))
      mm(:) = k
      mask(:) = (mm == 0)
      j = count (mask)
      print *, pack (mm, mask)
      if (size (pack (mm, mask)) /= j) STOP 1
      deallocate (mm, mask)
    end do
  end do
end
