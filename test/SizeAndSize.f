      Subroutine DbSaveMSG( Name )
      IMPLICIT NONE
      INTEGER     MAXCH 
      PARAMETER ( MAXCH=256)
      CHARACTER*(*) Name
      CHARACTER*(MAXCH) MSGName!问题2转出来的MAXCH len无法使用
      Save MSGName
      Data MSGName/ ' ' /
      write(*,*)"问题1转出来的MAXCH len无法使用"
      write(*,*)"Name=MSGName! 问题2 反向赋值"
      MSGName = Name
      return
      

       !Name=MSGName! 问题1 反向赋值
      end

      program main
       CHARACTER*8 Name
       parameter(Name='dsad')
       call DbSaveMSG(Name)

      end