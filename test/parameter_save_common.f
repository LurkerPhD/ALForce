      program prog
      save
      parameter(ld=2)
      integer nums_sve(ld)
      common /cmn/ nums_cmn(ld)
      nums_sve(1) = 0
      nums_sve(2) = 0
      nums_cmn(1) = 0
      nums_cmn(2) = 0

      write(6, *) nums_sve
      write(6, *) nums_cmn
      end
