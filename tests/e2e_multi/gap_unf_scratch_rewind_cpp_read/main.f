      program main
      implicit none
      integer :: unt, n
      unt = 10
      n = 5
      call prepare(unt, n)
      call read_mat(unt, n)
      end
