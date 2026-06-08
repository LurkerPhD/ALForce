      subroutine foo
      COMMON /IFPX1 / IBD8(100)
      character*4 IBD8
      DATA IBD8 /100*4H****    /

      print*,'|', IBD8(11), '|'
      print*,'|', IBD8(33), '|'
      print*,'|', IBD8(55), '|'
      print*,'|', IBD8(77), '|'
      print*,'|', IBD8(99), '|'
      end

      program main  
        call foo
        end

