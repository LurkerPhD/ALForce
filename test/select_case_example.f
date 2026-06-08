      program select_case_example
      implicit none
      integer :: value
    
      value = 2

      print *, '整数:'
      print *, value
    
      select case (value)
      case (0) ! TEST select_case
         print *, '你输入的是 0'
      case (1)
         print *, '你输入的是 1'
      case (2)    
         print *, '你输入的是 2'
      case default
         print *, '你输入的是其它数字'
      end select

      value = 3

      select case (value)
      case (0) 
         print *, '你输入的是 0'
      case (1)
         print *, '你输入的是 1'
      case (2)    
         print *, '你输入的是 2'
      case default
         print *, '你输入的是其它数字'
      end select
    
      end program select_case_example
    