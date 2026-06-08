      subroutine foo
      integer maxfeat,iversion,ifeat,ifeat2
      parameter (maxfeat=3)
      dimension ifeat(maxfeat,2)
      dimension ifeat2(maxfeat,2)
      common/marc_feature/iversion,ifeat,ifeat2

      data iversion / 1/
      data ifeat /1,2,3, 4,5,6/
      data ifeat2 /4,5,6,7,8,9/

      print*, iversion , ifeat, ifeat2
      end subroutine

      program main
            call foo
      end program