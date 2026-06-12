      program main
      INTEGER  ITYPA,ITYPB,ITYPC,IAT,IBT
      ITYPA = 2
      ITYPC = -1
      IAT = 0
      IBT = 0
      ITYPB = 1
      
      IF(MIN0(ITYPA,ITYPC,IAT,IBT,ITYPB) .EQ. -1)then
      write(*,*) "ok" 
      else
      write(*,*) "fail" 
      end if 
      IF(MIN0(ITYPA,ITYPC,IAT) .EQ. -1)then
      write(*,*) "ok" 
      else
      write(*,*) "fail" 
      end if 
      end