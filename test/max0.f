


      program main
      INTEGER  ITYPA,ITYPB,ITYPC,IAT,IBT
      ITYPA = 2
      ITYPC = 0
      IAT = 0
      IBT = 0
      ITYPB = 1
      IF(MAX0(ITYPA,ITYPC,IAT,IBT,ITYPB) .EQ. 2)then
      write(*,*) "ok" 
      end if 
      end