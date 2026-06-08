      program main
      integer,save::blkenv_bgnkey=1,blkenv_projno=2,&
      blkenv_versno=3,blkenv_opnflg=4,blkenv_tmpnam(12)=3

      print*, blkenv_bgnkey
      print*, blkenv_projno
      print*, blkenv_versno
      print*, blkenv_opnflg
      print*, BLKENV_tmpnam
      end