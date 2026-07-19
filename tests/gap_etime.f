      program gap_etime
      implicit none
      real(kind=4) array(2), totim
      call etime(array, totim)
      print *, "PASS"
      end
