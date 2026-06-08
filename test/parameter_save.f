      program prog
      integer size
      parameter(size=2)
      dimension nums_local(size)
      dimension nums_save(size)
      save nums_save
      nums_local(1) = 0
      nums_local(2) = 0
      nums_save(1) = 0
      nums_save(2) = 0

      write(6, *) nums_local
      write(6, *) nums_save
      end
