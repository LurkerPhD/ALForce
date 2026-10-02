! 带 *N 星号后缀的**类型函数**必须按该类型求值。
!
! COMPLEX*16 FUNCTION ZBEG / REAL*8 FUNCTION RBEG 是带种类后缀的外部函数。
! 若后缀被丢, 返回值按默认 REAL(4) 处理 -> 复数实部/虚部被截, 值错但不报错。
      PROGRAM CXRT
      COMPLEX*16 Z
      COMPLEX*16 ZBEG
      REAL*8     R
      REAL*8     RBEG
      EXTERNAL   ZBEG, RBEG
      Z = ZBEG( 2 )
      R = RBEG( 2 )
      WRITE(*,'(2F12.4)') DBLE(Z), R
      END
      COMPLEX*16 FUNCTION ZBEG( N )
      INTEGER N
      ZBEG = DCMPLX( 1.5D0*N, -2.5D0*N )
      END
      REAL*8 FUNCTION RBEG( N )
      INTEGER N
      RBEG = 3.5D0*N
      END
