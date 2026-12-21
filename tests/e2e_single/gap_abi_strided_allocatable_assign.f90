module m_abi_strided_copy
   implicit none
   type :: holder_t
      real(8), allocatable :: arr(:)
   end type holder_t
contains
   subroutine store_1d(h, src)
      type(holder_t), intent(inout) :: h
      real(8), intent(in) :: src(:)
      h%arr = src
   end subroutine store_1d
end module m_abi_strided_copy

program gap_abi_strided_allocatable_assign
   use m_abi_strided_copy
   implicit none
   type(holder_t) :: h
   real(8) :: mat(3, 2)
   integer :: ic

   mat(:, 1) = [10.0d0, 20.0d0, 30.0d0]
   mat(:, 2) = [40.0d0, 50.0d0, 60.0d0]

   do ic = 1, 3
      call store_1d(h, mat(ic, :))
      write(*, '(I1,2F6.1)') ic, h%arr(1), h%arr(2)
      if (abs(h%arr(1) - mat(ic, 1)) > 1.0d-12 .or. &
          abs(h%arr(2) - mat(ic, 2)) > 1.0d-12) then
         write(*, '(A)') 'MISMATCH'
         error stop 1
      end if
   end do
end program gap_abi_strided_allocatable_assign
