program gap_omp_private_array_abs
   implicit none
   integer, parameter :: wp = selected_real_kind(15, 307)
   real(wp) :: c6t(3)
   integer :: i, nz

   nz = 0
   !$omp parallel default(none) private(c6t) shared(nz)
   !$omp do reduction(+:nz)
   do i = 1, 2
      c6t(1) = -1.0_wp
      c6t(2) = 2.0_wp
      c6t(3) = real(i - 1, wp)
      if (any(abs(c6t) < epsilon(1.0_wp))) nz = nz + 1
   end do
   !$omp end do
   !$omp end parallel

   if (nz /= 1) stop 1
   print *, 'PASS', nz
end program gap_omp_private_array_abs
