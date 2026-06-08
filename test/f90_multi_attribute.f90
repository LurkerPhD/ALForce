      subroutine sub1
      integer,save :: num
      write(6, *) num
      num = num + 1
      return
      end

      subroutine sub2
      integer, dimension(3):: num
      num = (/1,2,3/)

      print*,num

      end

      program prog
      call sub1
      call sub1
      call sub2
      end
