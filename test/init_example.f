        PROGRAM INIT_EXAMPLE
            IMPLICIT NONE
            
            ! 整数类型
            INTEGER :: I = 10, J = 20, K = 30
            INTEGER :: COUNTER = 0
            
            ! 实数类型
            REAL :: X = 3.14, Y = 2.718, Z = 1.414
            REAL :: PI = 3.1415926535
            
            ! 双精度
            DOUBLE PRECISION :: D1 = 1.0D0, D2 = 2.5D-3
            
            ! 逻辑类型
            LOGICAL :: FLAG1 = .TRUE., FLAG2 = .FALSE.
            
            ! 字符类型
            CHARACTER(LEN=10) :: NAME = "John"
            CHARACTER(LEN=20) :: MESSAGE = "Hello, World!"
            
            ! 数组声明与初始化
            INTEGER :: ARR(5) = (/1, 2, 3, 4, 5/)
            
            ! 参数常量 (编译时常量)
            INTEGER, PARAMETER :: MAX_SIZE = 100
            REAL, PARAMETER :: GRAVITY = 9.81
            
            WRITE(*,*) '整数示例:'
            WRITE(*,*) 'I =', I, 'J =', J, 'K =', K
            
            WRITE(*,*) '实数示例:'
            WRITE(*,*) 'X =', X, 'Y =', Y, 'PI =', PI
            
            WRITE(*,*) '数组示例:'
            WRITE(*,*) 'ARR =', ARR
            
            WRITE(*,*) '字符示例:'
            WRITE(*,*) 'NAME = ', NAME
            WRITE(*,*) 'MESSAGE = ', MESSAGE
            
            END PROGRAM INIT_EXAMPLE