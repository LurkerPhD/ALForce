program gap_execute_command_line
   implicit none
   integer :: stat

   stat = -1
   call execute_command_line('true', exitstat=stat)
   write(*, '(a,i0)') 'exitstat=', stat
end program gap_execute_command_line
