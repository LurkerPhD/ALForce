      program main
      character*8 namestr
      CHARACTER*8 CNVNM2
      COMPLEX*16 Z,e
      REAL*8  L(3),a  
      real*8 pont
      COMPLEX*8  CZ
   
      
      dimension a(3),pont(3,4),CZ(3)

      a(1:3)=pont(1:3,2)-pont(1:3,1)
      DATA CNVNM2 / '@CON0000' /
      
      L(1)=REAL(Z**(1.D0/3.D0)/e)!专换类型的加减乘除问题
      write(*,*)"L1=", L(1)
      L(1)=REAL(Z**(1.D0/3.D0)-e)!
      write(*,*)"L2=", L(1)
      L(1)=REAL(Z**(1.D0/3.D0)+e)!
      write(*,*)"L3=", L(1)
      L(1)=REAL(Z**(1.D0/3.D0)*e)!
      write(*,*)"L4=", L(1)

      IF ( CZ(1) .NE. (0.0E0,0.0E0) ) then!专换类型的！=问题
        write(*,*)"L4=", CZ(1)
      endif
     
      end