module m_dummy_proc_opt
   implicit none

   abstract interface
      subroutine worker_iface(nshell, out_val)
         integer, optional, intent(in) :: nshell(:)
         integer, intent(out) :: out_val
      end subroutine worker_iface
   end interface

contains

   subroutine worker_impl(nshell, out_val)
      integer, optional, intent(in) :: nshell(:)
      integer, intent(out) :: out_val

      if (present(nshell)) then
         out_val = nshell(1)
      else
         out_val = -1
      end if
   end subroutine worker_impl

   subroutine run_via_dummy(cb, use_shell, out_val)
      procedure(worker_iface) :: cb
      logical, intent(in) :: use_shell
      integer, intent(out) :: out_val
      integer, allocatable :: nshell(:)

      if (use_shell) then
         allocate(nshell(1))
         nshell(1) = 42
      end if

      call cb(nshell, out_val)
   end subroutine run_via_dummy

end module m_dummy_proc_opt

program gap_dummy_proc_optional_unalloc_actual
   use m_dummy_proc_opt
   implicit none
   integer :: v1, v2

   call run_via_dummy(worker_impl, .false., v1)
   call run_via_dummy(worker_impl, .true., v2)

   write(*, '(A,I0,1X,I0)') 'RESULT: ', v1, v2
   if (v1 /= -1 .or. v2 /= 42) stop 1
end program gap_dummy_proc_optional_unalloc_actual
