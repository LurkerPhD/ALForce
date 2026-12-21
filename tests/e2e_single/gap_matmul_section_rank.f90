program gap_matmul_section_rank
   implicit none
   integer, parameter :: wp = selected_real_kind(15, 307)

   type :: cache_t
      real(wp) :: op(9, 9) = 0.0_wp
      real(wp) :: tmp(9, 9) = 0.0_wp
   end type cache_t

   type(cache_t) :: cache
   real(wp) :: ov(4, 4), expected(4, 4), err
   integer :: i, j

   ! Initialize 3x3 scaling block in op(2:4, 2:4) as a non-trivial matrix
   cache%op = 0.0_wp
   cache%op(1, 1) = 1.2_wp
   cache%op(2, 2) = 0.9_wp
   cache%op(3, 3) = 1.1_wp
   cache%op(4, 4) = 0.8_wp
   cache%op(2, 3) = 0.2_wp
   cache%op(3, 2) = 0.2_wp
   cache%op(2, 4) = 0.1_wp
   cache%op(4, 2) = 0.1_wp
   cache%op(3, 4) = 0.15_wp
   cache%op(4, 3) = 0.15_wp

   do j = 1, 4
      do i = 1, 4
         ov(i, j) = 0.1_wp * i + 0.01_wp * j
      end do
   end do

   expected = ov
   do j = 1, 4
      do i = 2, 4
         expected(i, j) = cache%op(i, 2) * ov(2, j) &
            & + cache%op(i, 3) * ov(3, j) &
            & + cache%op(i, 4) * ov(4, j)
      end do
   end do

   call apply_left(cache, 4, ov)

   err = maxval(abs(ov - expected))
   if (err > 1.0e-12_wp) then
      print '(A,ES12.4)', 'FAIL left err=', err
      do i = 1, 4
         print '(4F14.8)', ov(i, 1:4)
      end do
      stop 1
   end if

   print '(A)', 'PASS'

contains

   subroutine apply_left(c, dimi, block_overlap)
      type(cache_t), intent(inout) :: c
      integer, intent(in) :: dimi
      real(wp), intent(inout), contiguous :: block_overlap(:, :)

      c%tmp(2:4, :dimi) = matmul(c%op(2:4, 2:4), block_overlap(2:4, :dimi))
      block_overlap(2:4, :dimi) = c%tmp(2:4, :dimi)
   end subroutine apply_left

end program gap_matmul_section_rank
