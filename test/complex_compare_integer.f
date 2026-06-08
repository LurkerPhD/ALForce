        PROGRAM MAIN
            IMPLICIT NONE
            ! 声明变量
            INTEGER :: N, NROW, k1, ipoin1, i, idx
            INTEGER ARRAY_SIZE
            PARAMETER (ARRAY_SIZE = 50)
            COMPLEX :: A(ARRAY_SIZE), WORK(ARRAY_SIZE)
            COMPLEX :: ZERO
            
            ! 初始化参数值
            ZERO = (0.0, 0.0) 
            N = 10
            NROW = 5
            k1 = 2
            ipoin1 = 20
            
            ! 初始化数组
            DO i = 1, ARRAY_SIZE
                A(i) = CMPLX(REAL(i*2), REAL(i*3))  ! 赋初始值
                WORK(i) = CMPLX(REAL(i), 0.0)       ! WORK数组初始值
            END DO
            
            ! 计算索引位置并显示
            idx = NROW + k1
            PRINT *, "检查位置: WORK(", idx, ")"
            PRINT *, "原始值: ", WORK(idx)
            
            ! 测试场景1: 不满足条件的情况
            PRINT *, "--- 测试场景1: 不满足条件 ---"
            if(work(nrow+k1) .eq. -1234567) then
                A(IPOIN1-(N-K1)) = zero
                PRINT *, "执行了清零操作"
            else
                PRINT *, "未执行清零操作"
            end if
            
            ! 测试场景2: 满足条件的情况
            PRINT *, "--- 测试场景2: 满足条件 ---"
            WORK(idx) = (-1234567, 0.0)  ! 设置满足条件的值
            PRINT *, "修改后的值: ", WORK(idx)
            
            if(work(nrow+k1) .eq. -1234567) then
                A(IPOIN1-(N-K1)) = zero
                PRINT *, "执行了清零操作"
                PRINT *, "A(", IPOIN1-(N-K1), ") = ", A(IPOIN1-(N-K1))
            else
                PRINT *, "未执行清零操作"
            end if

        END PROGRAM MAIN
    
    




! program prog
        ! integer N, NROW, k1
        ! integer ipoin1
        ! COMPLEX  A(*), WORK(*)
        ! COMPLEX  ZERO

        ! if (work(nrow+k1) .eq. -1234567) then
        !     A(IPOIN1-(N-K1)) = zero
        ! end if
        ! end