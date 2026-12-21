module m_strided_vs
   implicit none
contains
   subroutine sub_inner(src, dst)
      real(8), intent(in) :: src(:, :)
      real(8), intent(out) :: dst(:, :)
      dst = 0.0d0
      dst([4, 2, 1], 3) = src([3, 5, 2], 1)
   end subroutine sub_inner

   subroutine sub_outer(src3, dst3)
      real(8), intent(in) :: src3(:, :, :)
      real(8), intent(out) :: dst3(:, :, :)
      integer :: k
      do k = 1, size(src3, 1)
         call sub_inner(src3(k, :, :), dst3(k, :, :))
      end do
   end subroutine sub_outer
end module m_strided_vs

program gap_strided_assumed_shape_vector_subscript_lhs
   use m_strided_vs, only : sub_outer
   implicit none
   real(8) :: src3(3, 5, 3), dst3(3, 5, 3)
   integer :: i, j, k

   do j = 1, 3
      do i = 1, 5
         do k = 1, 3
            src3(k, i, j) = dble(k * 100 + i * 10 + j)
         end do
      end do
   end do
   dst3 = -1.0d0

   call sub_outer(src3, dst3)

   do k = 1, 3
      write(*, '(A,I1,A,5F8.1)') 'k=', k, ' col3:', dst3(k, :, 3)
   end do
   if (dst3(1, 4, 3) /= src3(1, 3, 1) .or. &
       dst3(1, 2, 3) /= src3(1, 5, 1) .or. &
       dst3(1, 1, 3) /= src3(1, 2, 1) .or. &
       dst3(2, 4, 3) /= src3(2, 3, 1) .or. &
       dst3(3, 4, 3) /= src3(3, 3, 1)) then
      stop 1
   end if
end program gap_strided_assumed_shape_vector_subscript_lhs
