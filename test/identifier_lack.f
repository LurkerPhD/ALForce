      Subroutine identifier_lack (values)
      Integer values(1)
      values(1) = 1
      print *,values(1)
      end

      program main

      integer a
      a=4
      call identifier_lack(a)
      end