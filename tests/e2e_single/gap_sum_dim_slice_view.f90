program test_sum_dim_slice_view
   implicit none
   integer, parameter :: wp = selected_real_kind(15)
   type :: wfn_t
      real(wp), allocatable :: dpat(:, :, :)
   end type wfn_t
   type(wfn_t) :: wfn
   real(wp), allocatable :: tmp(:)
   real(wp) :: dipole(3)
   integer :: i, j

   allocate(wfn%dpat(3, 4, 2))
   allocate(tmp(3))
   tmp = 1.0_wp
   do j = 1, 4
      do i = 1, 3
         wfn%dpat(i, j, 1) = real(i * 10 + j, wp)
         wfn%dpat(i, j, 2) = real(-(i * 10 + j), wp)
      end do
   end do

   dipole(:) = tmp + sum(wfn%dpat(:, :, 1), 2)
   write(*, '(3F10.2)') dipole
   if (abs(dipole(1) - 51.0_wp) > 1.0e-12_wp) stop 1
   if (abs(dipole(2) - 91.0_wp) > 1.0e-12_wp) stop 2
   if (abs(dipole(3) - 131.0_wp) > 1.0e-12_wp) stop 3
   write(*, '(A)') 'PASS'
end program test_sum_dim_slice_view
