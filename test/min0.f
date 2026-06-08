      program main
      INTEGER  ITYPA,ITYPB,ITYPC,IAT,IBT
      ITYPA = 2
      ITYPC = 0
      IAT = 0
      IBT = 0
      ITYPB = 1
      
      IF(MIN0(ITYPA,ITYPC,IAT,IBT,ITYPB) .EQ. 2)then
      write(*,*) "ok" 
      end if 
      IF(MIN0(ITYPA,ITYPC,IAT) .EQ. 2)then
      write(*,*) "ok" 
      end if 
      end