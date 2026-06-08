      
      
      !argument of type "long *" is incompatible with parameter of type "FTNIMPLICITLEN={long}"
      !典型文件fstfsts.f
      SUBROUTINE MSGC (a)
      IMPLICIT NONE
      CHARACTER a*(*)
      end 

      program main
      CALL MSGC(0)
      write(*,*)'finish'
      end