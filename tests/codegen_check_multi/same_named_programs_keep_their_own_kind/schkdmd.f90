! 与 dchkdmd.f90 **同名**的 PROGRAM DMD_TEST, WP = real32。
! 两个单元必须各用各的 WP —— 推理、后果与判别力说明见 dchkdmd.f90。
      PROGRAM DMD_TEST
      use iso_fortran_env, only: real32
      IMPLICIT NONE
      integer, parameter :: WP = real32
      REAL(KIND=WP), ALLOCATABLE, DIMENSION(:) :: DA
      ALLOCATE(DA(2))
      DA(1) = 1.0_WP
      WRITE(6,*) DA(1)
      END
