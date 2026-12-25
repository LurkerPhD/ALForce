subroutine run_producer(ok)
   implicit none
   logical, intent(out) :: ok
   complex(8), allocatable :: a(:,:,:)

   interface
      subroutine write_cplx(arr, ok_out)
         implicit none
         complex(8), allocatable, intent(in) :: arr(:,:,:)
         logical, intent(out) :: ok_out
      end subroutine write_cplx
   end interface

   allocate(a(2, 2, 1))
   a = (1.5d0, -0.5d0)
   call write_cplx(a, ok)
   deallocate(a)
end subroutine run_producer
