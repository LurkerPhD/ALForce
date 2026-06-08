
      SUBROUTINE MSGPOP2(DATBUF)
      implicit none
      character*(*) datbuf
      integer j
      j = 2
      print*, index( datbuf(j:), '|' )
      print*, datbuf(:7), '|'
      print*, datbuf(7:), '|'
      END

      program main
      call msgpop2("hello world! | blabla")
      end
