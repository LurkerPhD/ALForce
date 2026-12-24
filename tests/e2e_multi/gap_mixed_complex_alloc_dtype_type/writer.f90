subroutine write_cplx(arr, ok_out)
   implicit none
   complex(8), allocatable, intent(in) :: arr(:,:,:)
   logical, intent(out) :: ok_out
   integer :: u, ios

   ok_out = .false.
   open(newunit=u, status='scratch', form='formatted', iostat=ios)
   if (ios /= 0) return
   write(u, *, iostat=ios) arr
   close(u)
   ok_out = (ios == 0)
end subroutine write_cplx
