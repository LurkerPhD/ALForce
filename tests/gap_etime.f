      program gap_etime
      implicit none
      real array(2), totim
      call etime(array, totim)
      print *, "PASS"
      end
